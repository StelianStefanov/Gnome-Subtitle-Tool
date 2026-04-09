import gi
import os
import re
import shutil

try:
    gi.require_version("Nautilus", "4.1")
except ValueError:
    gi.require_version("Nautilus", "4.0")
gi.require_version("Gtk", "4.0")

from gi.repository import GObject, Gio, Gtk, Nautilus

SUPPORTED_EXTENSIONS = (".mkv", ".mp4", ".mov")


class GtkMenuExtension(GObject.GObject, Nautilus.MenuProvider):
    def __init__(self):
        super().__init__()
        self._windows = []
        self._choosers = []

    def get_file_items(self, files):
        if not files:
            return []

        selected_uris = []
        selected_names = []
        for selected_file in files:
            file_name = selected_file.get_name()
            if not file_name.lower().endswith(SUPPORTED_EXTENSIONS):
                return []
            selected_uris.append(selected_file.get_uri())
            selected_names.append(file_name)

        item = Nautilus.MenuItem(
            name="MyExtension::OpenGtk",
            label="Find/Apply SRT Files",
            tip="Apply subtitle naming for one or multiple selected movies",
        )
        item.connect("activate", self.menu_activate_cb, selected_uris, selected_names)
        return [item]

    def _uri_to_path(self, uri):
        return Gio.File.new_for_uri(uri).get_path()

    def _find_srt_files(self, scan_root):
        srt_files = []
        for root, _, files in os.walk(scan_root):
            for file_name in files:
                if file_name.lower().endswith(".srt"):
                    srt_files.append(os.path.join(root, file_name))
        srt_files.sort()
        return srt_files

    def _find_srt_files_in_roots(self, roots):
        all_files = []
        seen = set()
        for root in roots:
            for srt_path in self._find_srt_files(root):
                if srt_path not in seen:
                    seen.add(srt_path)
                    all_files.append(srt_path)
        all_files.sort()
        return all_files

    def _find_media_files_in_roots(self, roots):
        media_files = []
        seen = set()
        for root in roots:
            for current_root, _, files in os.walk(root):
                for file_name in files:
                    if not file_name.lower().endswith(SUPPORTED_EXTENSIONS):
                        continue
                    full_path = os.path.join(current_root, file_name)
                    if full_path in seen:
                        continue
                    seen.add(full_path)
                    media_files.append(full_path)
        media_files.sort()
        return media_files

    def _open_srt_picker(self, _button, parent_window, selected_path_label, selected_state):
        chooser = Gtk.FileChooserNative(
            title="Choose SRT file",
            transient_for=parent_window,
            action=Gtk.FileChooserAction.OPEN,
            accept_label="Open",
            cancel_label="Cancel",
        )
        chooser.set_modal(True)
        chooser.set_select_multiple(False)

        srt_filter = Gtk.FileFilter()
        srt_filter.set_name("Subtitle files (*.srt)")
        srt_filter.add_pattern("*.srt")
        srt_filter.add_pattern("*.SRT")
        chooser.add_filter(srt_filter)

        chooser.connect(
            "response",
            self._on_srt_chooser_response,
            selected_path_label,
            selected_state,
            chooser,
        )
        self._choosers.append(chooser)
        chooser.show()

    def _on_srt_chooser_response(
        self, chooser, response, selected_path_label, selected_state, chooser_ref
    ):
        if response == Gtk.ResponseType.ACCEPT:
            chosen = chooser.get_file()
            if chosen is not None:
                chosen_path = chosen.get_path() or chosen.get_uri()
                if chosen_path and chosen_path.lower().endswith(".srt"):
                    selected_state["path"] = chosen_path
                    selected_path_label.set_label(f"Selected SRT: {chosen_path}")
        if chooser_ref in self._choosers:
            self._choosers.remove(chooser_ref)
        chooser.destroy()

    def _on_row_selected(self, _list_box, row, selected_path_label, selected_state):
        if row is None:
            return
        srt_path = row.get_tooltip_text()
        if srt_path:
            selected_state["path"] = srt_path
            selected_path_label.set_label(f"Selected SRT: {srt_path}")

    def _apply_subtitle_to_movie(self, srt_path, movie_path):
        if not os.path.isfile(srt_path) or not os.path.isfile(movie_path):
            return False

        movie_name = os.path.basename(movie_path)
        movie_base, movie_ext = os.path.splitext(movie_name)
        if movie_ext.lower() not in SUPPORTED_EXTENSIONS:
            return False

        movie_dir = os.path.dirname(movie_path)
        if not movie_dir or not os.path.isdir(movie_dir):
            return False

        target_path = os.path.join(movie_dir, f"{movie_base}.bg.srt")
        if os.path.abspath(srt_path) == os.path.abspath(target_path):
            return True

        if os.path.exists(target_path):
            os.remove(target_path)

        if os.path.dirname(os.path.abspath(srt_path)) == os.path.abspath(movie_dir):
            os.rename(srt_path, target_path)
        else:
            shutil.copy2(srt_path, target_path)
        return True

    def _apply_selected_to_movies(self, _button, selected_state, movie_paths):
        srt_path = selected_state.get("path")
        if not srt_path:
            return
        for movie_path in movie_paths:
            self._apply_subtitle_to_movie(srt_path, movie_path)

    def _extract_episode_tokens(self, file_base):
        tokens = set()
        lowered = file_base.lower()

        for season, episode in re.findall(r"(?:^|[^a-z0-9])s(\d{1,2})e(\d{1,2})(?:[^a-z0-9]|$)", lowered):
            tokens.add(f"s{int(season):02d}e{int(episode):02d}")
            tokens.add(f"e{int(episode):02d}")

        for season, episode in re.findall(r"(?:^|[^a-z0-9])(\d{1,2})x(\d{1,2})(?:[^a-z0-9]|$)", lowered):
            tokens.add(f"s{int(season):02d}e{int(episode):02d}")
            tokens.add(f"e{int(episode):02d}")

        for episode in re.findall(r"(?:^|[^a-z0-9])e(\d{1,3})(?:[^a-z0-9]|$)", lowered):
            tokens.add(f"e{int(episode):02d}")

        return tokens

    def _match_srt_for_movie(self, movie_path, srt_files):
        movie_base = os.path.splitext(os.path.basename(movie_path))[0].lower()
        movie_tokens = self._extract_episode_tokens(movie_base)
        exact = []
        prefix = []
        episode_match = []
        for srt_path in srt_files:
            srt_base = os.path.splitext(os.path.basename(srt_path))[0].lower()
            if srt_base == movie_base:
                exact.append(srt_path)
                continue
            if (
                srt_base.startswith(movie_base + ".")
                or srt_base.startswith(movie_base + "_")
                or srt_base.startswith(movie_base + " ")
            ):
                prefix.append(srt_path)
                continue
            if movie_tokens:
                srt_tokens = self._extract_episode_tokens(srt_base)
                if movie_tokens.intersection(srt_tokens):
                    episode_match.append(srt_path)
        if exact:
            return exact[0]
        if prefix:
            return prefix[0]
        if episode_match:
            return episode_match[0]
        return None

    def _auto_apply_by_name(self, _button, all_movie_paths, srt_files):
        for movie_path in all_movie_paths:
            matched_srt = self._match_srt_for_movie(movie_path, srt_files)
            if matched_srt is not None:
                self._apply_subtitle_to_movie(matched_srt, movie_path)

    def menu_activate_cb(self, _menu, selected_uris, selected_names):
        movie_paths = []
        for selected_uri in selected_uris:
            path = self._uri_to_path(selected_uri)
            if path:
                movie_paths.append(path)
        if not movie_paths:
            return

        scan_roots = sorted(set(os.path.dirname(path) for path in movie_paths if path))
        all_movie_paths = self._find_media_files_in_roots(scan_roots)
        srt_files = self._find_srt_files_in_roots(scan_roots)
        selected_state = {"path": None}

        win = Gtk.Window(title="SRT Files")
        win.set_default_size(820, 560)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(18)
        box.set_margin_bottom(18)
        box.set_margin_start(18)
        box.set_margin_end(18)

        selected_movies_label = Gtk.Label(
            label=f"Selected movies: {len(selected_names)} | Found movies: {len(all_movie_paths)}"
        )
        selected_movies_label.set_xalign(0)
        box.append(selected_movies_label)

        scan_label = Gtk.Label(label=f"Scanned folders: {len(scan_roots)}")
        scan_label.set_xalign(0)
        box.append(scan_label)

        summary = Gtk.Label(label=f"Found {len(srt_files)} .srt file(s)")
        summary.set_xalign(0)
        box.append(summary)

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        list_box = Gtk.ListBox()
        list_box.set_selection_mode(Gtk.SelectionMode.SINGLE)
        scroller.set_child(list_box)
        box.append(scroller)

        if srt_files:
            for srt_path in srt_files:
                row = Gtk.ListBoxRow()
                row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                row_box.set_margin_top(4)
                row_box.set_margin_bottom(4)
                row_box.set_margin_start(6)
                row_box.set_margin_end(6)
                path_label = Gtk.Label(label=srt_path)
                path_label.set_xalign(0)
                path_label.set_selectable(False)
                row_box.append(path_label)
                row.set_child(row_box)
                row.set_tooltip_text(srt_path)
                list_box.append(row)
        else:
            row = Gtk.ListBoxRow()
            empty_label = Gtk.Label(label="No .srt files found in selected folders.")
            empty_label.set_xalign(0)
            row.set_child(empty_label)
            row.set_sensitive(False)
            list_box.append(row)

        selected_label = Gtk.Label(label="Selected SRT: none")
        selected_label.set_xalign(0)
        selected_label.set_selectable(False)
        box.append(selected_label)

        list_box.connect("row-selected", self._on_row_selected, selected_label, selected_state)

        browse_button = Gtk.Button(label="Browse SRT File")
        browse_button.connect("clicked", self._open_srt_picker, win, selected_label, selected_state)
        box.append(browse_button)

        apply_selected_button = Gtk.Button(label="Apply Selected Subtitle")
        apply_selected_button.connect("clicked", self._apply_selected_to_movies, selected_state, movie_paths)
        box.append(apply_selected_button)

        auto_apply_button = Gtk.Button(label="Auto Apply by Name")
        auto_apply_button.connect("clicked", self._auto_apply_by_name, all_movie_paths, srt_files)
        box.append(auto_apply_button)

        close_button = Gtk.Button(label="Close")
        close_button.connect("clicked", lambda _btn: win.close())
        box.append(close_button)

        win.set_child(box)
        win.connect("close-request", self._on_window_close, win)
        self._windows.append(win)
        win.present()

    def _on_window_close(self, _window, win):
        if win in self._windows:
            self._windows.remove(win)
        return False
