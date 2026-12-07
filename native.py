"""GTK desktop window for Teraps. UI resources use the private teraps scheme."""
import concurrent.futures
import http.client
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("WebKit", "6.0")
gi.require_version("Soup", "3.0")
from gi.repository import Gio, GLib, Gtk, Soup, WebKit

from localrpc import ORIGIN, call

APP_ID = "org.teraps.Teraps"
MAX_BODY = 6 * 1024 * 1024
RESPONSE_HEADERS = {"content-security-policy", "cache-control", "referrer-policy", "x-content-type-options"}


class Teraps(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.window = None
        self.view = None
        self.ready = False
        self.draft_pending = False
        self.workers = concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix="teraps-rpc")

    def do_command_line(self, command_line):
        arguments = command_line.get_arguments()[1:]
        if arguments not in ([], ["--dictation"]):
            return 2
        self.draft_pending |= arguments == ["--dictation"]
        self.activate()
        self.deliver_draft()
        return 0

    def do_activate(self):
        if self.window is None:
            context = WebKit.WebContext.get_default()
            manager = context.get_security_manager()
            manager.register_uri_scheme_as_secure("teraps")
            manager.register_uri_scheme_as_cors_enabled("teraps")
            context.register_uri_scheme("teraps", self.handle_request)
            data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "teraps" / "interface"
            cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "teraps" / "interface"
            session = WebKit.NetworkSession.new(str(data), str(cache))
            session.connect("download-started", self.download_started)
            self.view = WebKit.WebView(web_context=context, network_session=session)
            self.view.get_settings().set_media_playback_requires_user_gesture(False)
            self.view.connect("decide-policy", self.navigation)
            self.view.connect("load-changed", self.loaded)
            self.view.connect("load-failed", self.load_failed)
            self.view.connect("context-menu", lambda *_: True)
            self.window = Gtk.ApplicationWindow(application=self, title="Teraps")
            self.window.set_default_size(1120, 780)
            self.window.set_size_request(420, 380)
            self.window.set_icon_name(APP_ID)
            self.window.set_child(self.view)
            self.window.connect("close-request", self.close_window)
            self.view.load_uri(ORIGIN + "/")
        self.window.present()

    def close_window(self, _window):
        self.window = None
        self.view = None
        self.ready = False
        return False

    def loaded(self, _view, event):
        if event == WebKit.LoadEvent.STARTED:
            self.ready = False
        elif event == WebKit.LoadEvent.FINISHED:
            self.ready = True
            self.deliver_draft()

    def load_failed(self, _view, _event, _uri, _error):
        self.ready = False
        return False

    def deliver_draft(self):
        if self.ready and self.draft_pending:
            self.draft_pending = False
            self.view.evaluate_javascript("window.terapsReceiveDraft?.()", -1, None, None, None, None)

    def navigation(self, _view, decision, kind):
        if kind not in (WebKit.PolicyDecisionType.NEW_WINDOW_ACTION, WebKit.PolicyDecisionType.NAVIGATION_ACTION):
            return False
        uri = decision.get_navigation_action().get_request().get_uri()
        target = urlsplit(uri)
        if kind == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
            if target.scheme == "teraps" and target.netloc == "app":
                return False
            if target.scheme == "blob":
                return False
        decision.ignore()
        if target.scheme in {"http", "https"} and target.hostname:
            Gio.AppInfo.launch_default_for_uri_async(uri, None, None, None)
        return True

    def download_started(self, _session, download):
        download.connect("decide-destination", self.download_destination)

    def download_destination(self, download, suggested):
        if self.window is None:
            download.cancel()
            return True
        chooser = Gtk.FileDialog(title="Salvar arquivo", initial_name=Path(suggested).name)
        chooser.save(self.window, None, self.save_download, download)
        return True

    def save_download(self, chooser, result, download):
        try:
            destination = chooser.save_finish(result)
            download.set_allow_overwrite(True)
            download.set_destination(destination.get_path())
        except GLib.Error:
            download.cancel()

    def handle_request(self, request, *_):
        uri = urlsplit(request.get_uri())
        path = uri.path or "/"
        method = request.get_http_method()
        if uri.netloc != "app" or method not in {"GET", "POST", "PUT", "DELETE"}:
            self.reply(request, 403, "Forbidden", [], b"")
            return
        if not (path == "/" or path.startswith(("/api/", "/static/"))):
            self.reply(request, 404, "Not Found", [], b"")
            return
        request_headers = request.get_http_headers()
        kind = request_headers.get_one("Content-Type") if request_headers else None
        if request_headers and request_headers.get_one("Origin") not in (None, ORIGIN):
            self.reply(request, 403, "Forbidden", [], b"")
            return
        payload = bytearray()
        stream = request.get_http_body()
        try:
            while stream is not None:
                chunk = stream.read_bytes(65536, None).get_data()
                if not chunk:
                    break
                payload.extend(chunk)
                if len(payload) > MAX_BODY:
                    self.reply(request, 413, "Payload Too Large", [("Content-Type", "application/json")],
                               b'{"error":"A mensagem excedeu o tamanho permitido."}')
                    return
        except GLib.Error:
            self.reply(request, 400, "Bad Request", [], b"")
            return
        route = path + ("?" + uri.query if uri.query else "")
        request_job = self.workers.submit(call, method, route, bytes(payload) if stream else None, kind)
        request_job.add_done_callback(lambda job: GLib.idle_add(self.finish_request, request, job))

    def finish_request(self, request, job):
        try:
            self.reply(request, *job.result())
        except (OSError, http.client.HTTPException):
            error = "O serviço local do Teraps está indisponível."
            if urlsplit(request.get_uri()).path == "/":
                self.reply(request, 503, "Service Unavailable", [("Content-Type", "text/html; charset=utf-8")],
                           f"""<!doctype html><meta charset="utf-8"><title>Teraps</title>
                           <h1>Teraps</h1><p>{error}</p><a href="/">Tentar novamente</a>""".encode())
            else:
                self.reply(request, 503, "Service Unavailable", [("Content-Type", "application/json")],
                           json.dumps({"error": error}).encode())
        return GLib.SOURCE_REMOVE

    def reply(self, request, status, reason, headers, body):
        stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(body))
        response = WebKit.URISchemeResponse.new(stream, len(body))
        response.set_status(status, reason)
        outgoing = Soup.MessageHeaders.new(Soup.MessageHeadersType.RESPONSE)
        for key, value in headers:
            if key.lower() == "content-type":
                outgoing.append(key, value)
                response.set_content_type(value.split(";", 1)[0])
            elif key.lower() in RESPONSE_HEADERS:
                outgoing.append(key, value)
        response.set_http_headers(outgoing)
        request.finish_with_response(response)


if __name__ == "__main__":
    GLib.set_application_name("Teraps")
    sys.exit(Teraps().run(sys.argv))
