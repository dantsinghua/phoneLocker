"""Run the same WSGI entry point used in integration tests over HTTP or TLS."""
import logging
from socketserver import ThreadingMixIn
import ssl
import threading
import webbrowser
from wsgiref.simple_server import make_server, WSGIRequestHandler, WSGIServer

from .web import create_app
from .push import start_worker

log = logging.getLogger("cabinet.http")


class RequestHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        # Never log credentials, session headers, query filters or uploaded form data.
        log.info("%s %s %r %s", self.client_address[0], self.command,
                 getattr(self,"path","").split("?",1)[0], code)


class DepartmentServer(ThreadingMixIn, WSGIServer):
    daemon_threads = False
    request_queue_size = 64

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(32)
        self.tls_context = None
        super().__init__(*args, **kwargs)

    def get_request(self):
        sock, addr=super().get_request()
        sock.settimeout(30)
        return sock,addr

    def process_request(self, request, client_address):
        self.slots.acquire()
        try:super().process_request(request,client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            if self.tls_context:
                try:request=self.tls_context.wrap_socket(request,server_side=True)
                except (OSError,ssl.SSLError):
                    request.close()
                    return
            super().process_request_thread(request,client_address)
        finally:self.slots.release()


def serve(db_path, host, port, cert=None, key=None, secure_cookie=False,open_browser=False,
          mount_path="",trust_loopback_proxy=False):
    if bool(cert)!=bool(key):raise ValueError("TLS certificate and key must be supplied together")
    context=None
    if cert:
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version=ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert,key)
    application=create_app(db_path,secure_cookie=bool(context or secure_cookie),mount_path=mount_path,
                           trust_loopback_proxy=trust_loopback_proxy)
    with make_server(host,port,application,server_class=DepartmentServer,handler_class=RequestHandler) as httpd:
        httpd.tls_context=context
        if context:httpd.base_environ["HTTPS"]="on"
        effective_port=httpd.server_address[1]
        print(f"Cabinet service listening on {'https' if context else 'http'}://{host}:{effective_port}{mount_path}/",flush=True)
        if open_browser:
            browser_host="127.0.0.1" if host=="0.0.0.0" else host
            threading.Thread(target=webbrowser.open,args=(f"{'https' if context else 'http'}://{browser_host}:{effective_port}{mount_path}/",),daemon=True).start()
        stop_worker=start_worker(db_path)
        try:httpd.serve_forever()
        except KeyboardInterrupt:pass
        finally:stop_worker()
