"""Serve a development bundle over HTTPS using an explicitly supplied certificate."""
import argparse
import functools
import http.server
import ssl

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('directory')
parser.add_argument('--cert', required=True)
parser.add_argument('--key', required=True)
parser.add_argument('--bind', default='127.0.0.1')
parser.add_argument('--port', type=int, default=8443)
args = parser.parse_args()
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=args.directory)
server = http.server.ThreadingHTTPServer((args.bind, args.port), handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(args.cert, args.key)
server.socket = context.wrap_socket(server.socket, server_side=True)
print('HTTPS bundle server listening on %s:%d' % (args.bind, args.port), flush=True)
try:
    server.serve_forever()
finally:
    server.server_close()
