"""Local read-only storefront backed by the existing Softline catalog snapshot."""
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import json, mimetypes, sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from softline_catalog.catalog import Catalog, offer_data, SUMMARY
from softline_store_demo.product_details import ProductDetails

ROOT = Path(__file__).resolve().parent
FAVICON = ROOT.parent / "softline_web" / "ui" / "public" / "favicon.svg"
PRODUCT_DETAILS = ProductDetails()

class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, kind):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Robots-Tag', 'noindex, nofollow')
        self.end_headers()
        self.wfile.write(body)
    def json(self, data, status=200): self.send(status, json.dumps(data, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
    def do_GET(self):
        p = urlparse(self.path); q = parse_qs(p.query)
        if p.path.startswith('/api/products/') and p.path.endswith('/details'):
            product_id = p.path.removeprefix('/api/products/').removesuffix('/details')
            catalog = Catalog()
            try:
                offer = catalog.get_offer(product_id)
            finally:
                catalog.close()
            if offer is None:
                return self.json({'error': 'Товар не найден'}, 404)
            details = PRODUCT_DETAILS.read(offer)
            if details is None:
                return self.json({'error': 'Данные Softline временно недоступны'}, 503)
            return self.json(details)
        if p.path.startswith('/api/'):
            catalog = Catalog()
            try:
                if p.path == '/api/meta': return self.json(catalog.metadata())
                if p.path == '/api/categories':
                    rows = catalog.db.execute('SELECT id,name FROM categories WHERE parent_id IS NULL ORDER BY name').fetchall()
                    return self.json([dict(r) for r in rows])
                if p.path.startswith('/api/products/'):
                    row = catalog.get_offer(p.path.rsplit('/', 1)[-1]); return self.json(row if row else {'error':'Товар не найден'}, 200 if row else 404)
                if p.path == '/api/products':
                    query = q.get('q',[''])[0].strip()[:150]; category = q.get('category',[''])[0]
                    try: page = max(1, min(int(q.get('page',['1'])[0]), 10000))
                    except ValueError: page = 1
                    limit = 24
                    if query:
                        # Search uses the catalog's FTS ranking; pagination is bounded to its 50 best matches.
                        all_rows = catalog.search(query, category_id=category or None, limit=50)
                        rows = all_rows[(page-1)*limit:page*limit]; more = len(all_rows) > page*limit
                    else:
                        where = 'WHERE category_id IN (WITH RECURSIVE subtree(id) AS (SELECT id FROM categories WHERE id = ? UNION ALL SELECT c.id FROM categories c JOIN subtree s ON c.parent_id = s.id) SELECT id FROM subtree)' if category else ''
                        args = [category] if category else []
                        sql = f'SELECT {SUMMARY} FROM offers {where} ORDER BY available DESC, rowid LIMIT ? OFFSET ?'
                        result = catalog.db.execute(sql, (*args, limit+1, (page-1)*limit)).fetchall()
                        more = len(result)>limit; rows = [offer_data(r) for r in result[:limit]]
                    if catalog.images:
                        for row in rows:
                            image = catalog.images.execute('SELECT url FROM images JOIN urls ON urls.id=images.url_id WHERE offer_id=?', (row['offer_id'],)).fetchone()
                            row['image'] = image[0] if image else None
                    return self.json({'items':rows,'page':page,'has_more':more})
                return self.json({'error':'Не найдено'},404)
            finally: catalog.close()
        if p.path == "/favicon.svg":
            return self.send(200, FAVICON.read_bytes(), "image/svg+xml")
        filename = {'/':'index.html','/app.js':'app.js','/style.css':'style.css','/logo.svg':'logo.svg','/manrope.woff2':'manrope.woff2'}.get(p.path)
        if p.path.startswith(('/product/','/catalog')): filename='index.html'
        if not filename: return self.send(404,b'Not found','text/plain')
        file=ROOT/filename; self.send(200,file.read_bytes(),mimetypes.guess_type(str(file))[0] or 'application/octet-stream')

if __name__ == '__main__':
    import os
    port=int(os.environ.get('PORT','8780')); print(f'Витрина: http://127.0.0.1:{port}', flush=True)
    ThreadingHTTPServer(('127.0.0.1',port), Handler).serve_forever()
