# VIDEOShop IA — backend atualizado (leitura pública aprimorada)

Este pacote contém a interface web e um backend FastAPI. A versão estática publicada na Netlify, sozinha, **não executa a leitura dos marketplaces**: ela precisa chamar este backend hospedado em um serviço Python com HTTPS.

## O que foi melhorado nesta versão
- Resolve redirecionamentos de links curtos antes de analisar a página.
- Usa cabeçalhos de navegador móvel e idioma pt-BR.
- Lê metadados Open Graph/Twitter, JSON-LD padrão Product e imagens diretas da galeria.
- Retorna mensagens explícitas quando a loja bloqueia a leitura ou não expõe dados públicos.
- Não tenta contornar CAPTCHA, login, controles de acesso ou proteções anti-bot.

## Limitação importante — Shopee
Essas melhorias podem recuperar dados quando a página pública os entrega, mas **não garantem leitura da Shopee**. Quando a Shopee exige sessão ou bloqueia servidores externos, a solução estável é a API oficial de afiliados/parceiros, com credenciais autorizadas. Este pacote ainda não inclui credenciais nem uma integração oficial já aprovada.

## Executar
Requisitos: Python 3.10+, FFmpeg no PATH.

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Abra `http://localhost:8000`.

## Publicação
Hospede este backend em um serviço compatível com Python/FastAPI e FFmpeg. A Netlify atual continua podendo hospedar a interface estática, mas será necessário configurar no frontend a URL pública do backend (API base URL) e habilitar CORS restrito ao domínio da interface. **Não substitua o site atual na Netlify por este ZIP**: ele é o pacote do backend e da interface de desenvolvimento, não um deploy Netlify pronto.

## Segurança antes de produção
O MVP ainda precisa de proteção SSRF com validação DNS/IP em cada redirecionamento, autenticação, quotas, limites de tamanho, armazenamento privado, fila de renderização, limpeza de arquivos, CORS restrito e política de privacidade. Não o exponha publicamente sem essas medidas.
