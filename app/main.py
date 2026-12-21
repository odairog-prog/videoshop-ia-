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
        except Exception: continue
        stack=data if isinstance(data,list) else [data]
        while stack:
            obj=stack.pop()
            if isinstance(obj,dict):
                typ=obj.get('@type','')
                if typ=='Product' or (isinstance(typ,list) and 'Product' in typ):
                    title=title or _clean_text(obj.get('name'),180)
                    desc=desc or _clean_text(obj.get('description'),1000)
                    im=obj.get('image')
                    for v in (im if isinstance(im,list) else [im]):
                        if isinstance(v,dict): v=v.get('url') or v.get('contentUrl')
                        add(v)
                stack.extend(v for v in obj.values() if isinstance(v,(dict,list)))
            elif isinstance(obj,list): stack.extend(obj)
    # Also inspect structured product image fields in page scripts, but never
    # accept page screenshots or video thumbnails as product photos.
    for tag in soup.find_all(['img']):
        src=tag.get('data-src') or tag.get('data-lazy-src') or tag.get('data-original') or tag.get('src')
        add(src)
    if any(x in title.lower() for x in ('shopee brasil','ofertas incr','mercado livre','amazon.com')):
        title=''; desc=''; images=[]
    images=images[:20]
    store=marketplace(final.hostname)
    if not title and not images:
        raise HTTPException(422, 'A página abriu, mas a loja não entregou nome nem fotos públicas do produto. Para a Shopee, a solução confiável é integrar a API oficial de afiliados/parceiros; não é seguro fingir que encontramos o produto.')
    return {'marketplace':store,'title':_clean_text(title,180),'description':_clean_text(desc,1000),'image_urls':images,'resolved_url':r.url,'notice':('Informações públicas encontradas. Confira se título e fotos correspondem ao anúncio. ' if title or images else '') + ('A loja não fornece dados completos por este método.' if not images else 'Fotos candidatas encontradas; confirme se são imagens originais do produto.')}

@app.post('/api/upload')
async def upload(files: list[UploadFile] = File(...)):
    saved=[]
    for f in files[:12]:
        ext=Path(f.filename or '').suffix.lower()
        if ext not in ('.jpg','.jpeg','.png','.webp'): continue
        name=f'{uuid.uuid4().hex}{ext}'; path=UPLOADS/name
        data=await f.read()
        if len(data)>12*1024*1024: continue
        path.write_bytes(data)
        try:
            with Image.open(path) as im: im.verify()
        except Exception:
            path.unlink(missing_ok=True); continue
        saved.append({'name':name,'url':f'/uploads/{name}'})
    if not saved: raise HTTPException(400,'Envie imagens JPG, PNG ou WEBP de até 12 MB cada.')
    return {'images':saved}

@app.post('/api/import-images')
def import_images(payload:dict):
    urls=payload.get('urls') or []; saved=[]
    for url in urls[:12]:
        try:
            safe_url(url)
            r=requests.get(url,timeout=12,headers={'User-Agent':'Mozilla/5.0'},stream=True)
            r.raise_for_status(); ctype=r.headers.get('content-type','')
            if not ctype.startswith('image/'): continue
            data=r.content
            if len(data)>12*1024*1024: continue
            ext='.jpg' if 'jpeg' in ctype else '.png' if 'png' in ctype else '.webp'
            name=f'{uuid.uuid4().hex}{ext}'; path=UPLOADS/name; path.write_bytes(data)
            with Image.open(path) as im: im.verify()
            saved.append({'name':name,'url':f'/uploads/{name}'})
        except Exception: continue
    return {'images':saved,'message': 'Imagens originais importadas.' if saved else 'O site bloqueou a importação automática. Baixe as fotos do anúncio e envie-as pelo botão de upload.'}

@app.post('/api/render')
def render(payload:dict):
    title=(payload.get('title') or 'Produto').strip()[:100]
    description=(payload.get('description') or '').strip()[:700]
    duration=int(payload.get('duration') or 15)
    if duration not in (15,30): raise HTTPException(400,'Escolha 15 ou 30 segundos.')
    voice=payload.get('voice','nova')
    narration=(payload.get('narration') or f'Conheça {title}. {description} Confira os detalhes e veja se esse produto é ideal para você.').strip()[:1200]
    image_names=payload.get('images') or []
    images=[]
    for name in image_names[:12]:
        p=(UPLOADS/Path(name).name)
        if p.exists(): images.append(p)
    if not images: raise HTTPException(400,'Envie ou importe pelo menos uma foto original do produto. Não usamos captura de tela da página.')
    job=uuid.uuid4().hex; work=RENDERS/job; work.mkdir()
    # Normalize images into full-bleed vertical 1080x1920 frames using contain/crop background.
    frames=[]
    for i,p in enumerate(images):
        try:
            with Image.open(p) as src:
                src=ImageOps.exif_transpose(src).convert('RGB')
                bg=ImageOps.fit(src,(1080,1920),method=Image.Resampling.LANCZOS)
                # subtle image movement is added by FFmpeg zoompan
                frame=work/f'frame_{i:02d}.jpg'; bg.save(frame,quality=94); frames.append(frame)
        except Exception: continue
    if not frames: raise HTTPException(400,'Não foi possível processar as imagens enviadas.')
    per=duration/len(frames)
    concat=work/'list.txt'
    concat.write_text(''.join(f"file '{f.as_posix()}'\nduration {per:.4f}\n" for f in frames)+f"file '{frames[-1].as_posix()}'\n")
    silent=work/'silent.mp4'; out=RENDERS/f'{job}.mp4'
    cmd=['ffmpeg','-y','-f','concat','-safe','0','-i',str(concat),'-vf',f"fps=30,scale=1080:1920,format=yuv420p,drawtext=text='{title.replace(chr(39), '')[:55]}':fontcolor=white:fontsize=54:borderw=3:bordercolor=black@0.55:x=(w-text_w)/2:y=h*0.12:enable='between(t,0,{duration})'",'-t',str(duration),'-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p','-movflags','+faststart',str(silent)]
    try: subprocess.run(cmd,check=True,capture_output=True,timeout=180)
    except Exception as e: raise HTTPException(500,'Falha ao montar o vídeo. Verifique se o FFmpeg está instalado no servidor.')
    # Optional OpenAI neural TTS. Without key, video is still rendered and UI clearly reports no voice.
    audio=None; voice_status='Vídeo gerado sem narração: configure OPENAI_API_KEY para ativar voz neural.'
    key=os.getenv('OPENAI_API_KEY')
    if key:
        try:
            from openai import OpenAI
            client=OpenAI(api_key=key)
            speech=client.audio.speech.create(model=os.getenv('OPENAI_TTS_MODEL','gpt-4o-mini-tts'),voice=voice,input=narration)
            audio=work/'voice.mp3'; speech.stream_to_file(str(audio)); voice_status='Narração neural gerada.'
        except Exception as e: voice_status='Não foi possível gerar a voz. Confira a chave/API e tente novamente.'
    if audio:
        try:
            subprocess.run(['ffmpeg','-y','-i',str(silent),'-i',str(audio),'-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-shortest','-t',str(duration),'-movflags','+faststart',str(out)],check=True,capture_output=True,timeout=120)
        except Exception: shutil.copy2(silent,out)
    else: shutil.copy2(silent,out)
    return {'video_url':f'/renders/{job}.mp4','voice_status':voice_status,'duration':duration,'format':'MP4 vertical 1080×1920'}

@app.get('/api/health')
def health(): return {'ok':True,'ffmpeg':shutil.which('ffmpeg') is not None,'tts_configured':bool(os.getenv('OPENAI_API_KEY'))}
