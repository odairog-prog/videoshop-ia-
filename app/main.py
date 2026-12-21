from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pathlib import Path
from urllib.parse import urlparse, urljoin
from dotenv import load_dotenv
from bs4 import BeautifulSoup
from PIL import Image, ImageOps
import requests, os, re, uuid, json, subprocess, shutil, textwrap

ROOT = Path(__file__).resolve().parent.parent
UPLOADS = ROOT / 'uploads'; RENDERS = ROOT / 'renders'; STATIC = ROOT / 'static'
for p in (UPLOADS, RENDERS, STATIC): p.mkdir(exist_ok=True)
load_dotenv(ROOT / '.env')
app = FastAPI(title='VideoShop IA')
# Interface Netlify: ajuste VIDEOshop_ALLOWED_ORIGINS no ambiente do servidor.
_origins = [x.strip() for x in os.getenv('VIDEOSHOP_ALLOWED_ORIGINS', 'https://lucent-liger-3cb09d.netlify.app').split(',') if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=_origins, allow_credentials=False, allow_methods=['GET','POST','OPTIONS'], allow_headers=['Content-Type','Authorization'])
app.mount('/static', StaticFiles(directory=STATIC), name='static')
app.mount('/uploads', StaticFiles(directory=UPLOADS), name='uploads')
app.mount('/renders', StaticFiles(directory=RENDERS), name='renders')

ALLOWED_HOSTS = ('shopee.', 'mercadolivre.', 'mercadolibre.', 'amazon.', 'tiktok.com', 'tiktokshop.')

def safe_url(url: str):
    u = urlparse(url)
    if u.scheme not in ('http','https') or not u.hostname: raise HTTPException(400, 'Informe um link HTTP/HTTPS válido.')
    # Basic SSRF protection: reject local/private hostnames and IP ranges.
    host = u.hostname.lower()
    if host in ('localhost', '127.0.0.1', '0.0.0.0') or host.endswith('.local'):
        raise HTTPException(400, 'Esse endereço não pode ser consultado.')
    return u

def marketplace(host):
    h = host.lower()
    if 'shopee' in h: return 'Shopee'
    if 'mercadolivre' in h or 'mercadolibre' in h: return 'Mercado Livre'
    if 'amazon' in h: return 'Amazon'
    if 'tiktok' in h: return 'TikTok Shop / TikTok'
    return 'Site não identificado'

@app.get('/', response_class=HTMLResponse)
def home(): return (STATIC/'index.html').read_text(encoding='utf-8')

def _clean_text(value, limit=1000):
    if not value: return ''
    return re.sub(r'\\s+', ' ', str(value)).strip()[:limit]

def _image_candidate(value, base):
    if not isinstance(value, str): return None
    value=value.strip().replace('\\u002F','/').replace('\\/','/')
    if value.startswith('//'): value='https:'+value
    full=urljoin(base,value)
    parsed=urlparse(full)
    if parsed.scheme not in ('http','https') or not parsed.hostname: return None
    low=full.lower()
    if not any(x in low for x in ('.jpg','.jpeg','.png','.webp','image','img','product','goods','item','cdn')): return None
    if any(x in low for x in ('sprite','logo','avatar','icon','placeholder')): return None
    return full

@app.post('/api/extract')
def extract(payload: dict):
    url = (payload.get('url') or '').strip(); u = safe_url(url)
    # Redirect resolution supports common short product links. It does not bypass
    # CAPTCHA, login walls, app-only pages, or marketplace anti-bot controls.
    headers={
      'User-Agent':'Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36',
      'Accept':'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
      'Accept-Language':'pt-BR,pt;q=0.9,en;q=0.8',
      'Cache-Control':'no-cache'
    }
    try:
        r=requests.get(url,timeout=22,headers=headers,allow_redirects=True)
        final=urlparse(r.url)
        safe_url(r.url)
        if r.status_code >= 400:
            raise ValueError(f'HTTP {r.status_code}')
        if 'text/html' not in r.headers.get('content-type',''):
            raise ValueError('O endereço não retornou uma página de produto.')
    except Exception as e:
        raise HTTPException(422, 'A loja não liberou a leitura automática deste link (bloqueio, redirecionamento ou página que exige sessão). O link foi recebido, mas os dados não puderam ser confirmados. Isso precisa de API/parceria oficial da loja; não vamos inventar produto ou imagens.')
    soup=BeautifulSoup(r.text,'html.parser')
    def meta(*names):
        for n in names:
            x=soup.find('meta',attrs={'property':n}) or soup.find('meta',attrs={'name':n})
            if x and x.get('content'): return _clean_text(x['content'],1500)
        return ''
    title=meta('og:title','twitter:title','product:title') or (soup.title.get_text(' ',strip=True) if soup.title else '')
    desc=meta('og:description','description','twitter:description','product:description')
    images=[]
    def add(v):
        x=_image_candidate(v,r.url)
        if x and x not in images: images.append(x)
    for tag in soup.find_all('meta'):
        if tag.get('property') in ('og:image','og:image:url','twitter:image') or tag.get('name')=='twitter:image': add(tag.get('content'))
    # Product JSON-LD is a common, standards-based source on many shops.
    for tag in soup.find_all('script',type='application/ld+json'):
        raw=tag.string or tag.get_text()
        try: data=json.loads(raw)
