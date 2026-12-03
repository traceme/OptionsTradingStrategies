"""CRWV 替代估值的补充公开证据；单次抓取、分源存档、不覆盖旧研究。"""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import io
import json
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'research/valuation/crwv_alt_2026-11-13'
SOURCES={
 'call_2026q3':'https://s205.q4cdn.com/133937190/files/content_files/CoreWeave-3Q26-Transcript-_1_.pdf',
 'slides_2026q3':'https://s205.q4cdn.com/133937190/files/content_files/CoreWeave-3Q26-Earnings-Presentation-Final.pdf',
 'proxy_2025':'https://materials.proxyvote.com/Approved/21874A/20250919/NPS_617842.PDF',
 'bofa_20261111':'https://www.benzinga.com/analyst-stock-ratings/analyst-color/26/11/63150854/coreweave-crwv-stock-bank-of-america-price-target',
 'bofa_yahoo_20261112':'https://finance.yahoo.com/markets/stocks/articles/could-coreweave-actually-climb-130-125641706.html',
}

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def main():
 BASE.mkdir(parents=True,exist_ok=True);mp=BASE/'sources.json';manifest=json.loads(mp.read_text()) if mp.exists() else {}
 for key,url in SOURCES.items():
  out=BASE/'raw'/key;out.mkdir(parents=True,exist_ok=True)
  p=out/('source.pdf' if url.lower().endswith('.pdf') else 'source.html');text=out/'source.txt'
  if key in manifest and 'error' not in manifest[key]:
   assert sha(p)==manifest[key]['sha256'] and sha(text)==manifest[key]['text_sha256'];print('cached',key);continue
  try:
   if not p.exists():
    r=requests.get(url,timeout=90,headers={'User-Agent':'OptionsValuationResearch research@example.com'});r.raise_for_status()
    if len(r.content)<1000:raise ValueError('响应过短')
    p.write_bytes(r.content)
   if p.suffix=='.pdf':
    pdf=PdfReader(io.BytesIO(p.read_bytes()))
    s='\n\n'.join(f'--- PDF PAGE {i+1} ---\n'+(page.extract_text() or '') for i,page in enumerate(pdf.pages))
   else:
    soup=BeautifulSoup(p.read_bytes(),'html.parser')
    for tag in soup(['script','style']):tag.decompose()
    s=soup.get_text('\n',strip=True)
   if text.exists():raise ValueError('不覆盖已有提取文本')
   text.write_text(s)
   manifest[key]=dict(url=url,retrieved_utc=datetime.now(timezone.utc).isoformat(),path=str(p.relative_to(ROOT)),sha256=sha(p),text_path=str(text.relative_to(ROOT)),text_sha256=sha(text))
   print('ok',key,len(s),flush=True)
  except Exception as e:
   manifest[key]=dict(url=url,error=str(e));print('FAILED',key,str(e),flush=True)
  mp.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
 return int(any('error' in v for v in manifest.values()))

if __name__=='__main__':raise SystemExit(main())
