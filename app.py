import sys

from stockdesk import create_app

app = create_app()

if __name__ == "__main__":
    if "--desktop" in sys.argv:
        from werkzeug.serving import make_server

        server = make_server("127.0.0.1", 0, app, threaded=True)
        print(f"STOCKDESK_READY {server.server_port}", flush=True)
        server.serve_forever()
    else:
        app.run(host="127.0.0.1", port=5000)
