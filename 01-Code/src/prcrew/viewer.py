"""Export a Persian, network-free trace explorer. The report never reads candidate code."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
from pathlib import Path

from .evidence import redact

_PRIVATE = re.compile(
    r"^(?:authorization|api[-_]?key|password|access_token|secret|cookie|credentials?)$", re.I
)
_BIDI = re.compile(r"[\u202a-\u202e\u2066-\u2069]")


def _clean(value):
    if isinstance(value, dict):
        return {
            _clean(k): "[REDACTED]" if _PRIVATE.fullmatch(k) else _clean(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, str):
        return _BIDI.sub("", redact(value))
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _read(path: Path, ceiling: int = 1_048_576) -> str:
    if path.is_symlink() or not path.is_file():
        return ""
    if path.stat().st_size > ceiling:
        raise ValueError(f"{path.name} exceeds {ceiling} bytes")
    return path.read_text(encoding="utf-8")


def _load(directory: Path, root: Path) -> dict:
    rows, warnings = [], []
    previous = "0" * 64
    chain = True
    text = _read(directory / "trace.jsonl", 8 * 1024 * 1024)
    for n, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("data"), dict):
                raise ValueError
        except ValueError:
            warnings.append(f"رویداد ناخوانا در خط {n}")
            chain = False
            continue
        chain &= row.get("id") == len(rows) + 1 and row.get("prev") == previous
        previous = hashlib.sha256(line.encode()).hexdigest()
        rows.append(
            {key: row.get(key) for key in ("id", "utc", "elapsed_s", "role", "event", "data")}
        )

    def sidecar(name: str) -> dict:
        try:
            value = json.loads(_read(directory / name) or "{}")
            if isinstance(value, dict):
                return value
        except ValueError:
            pass
        warnings.append(f"فایل {name} خوانده نشد")
        return {}

    final = next((r["data"] for r in reversed(rows) if r["event"] == "finish"), {})
    return _clean(
        {
            "name": directory.relative_to(root).as_posix() if root != directory else root.name,
            "events": rows,
            "chain": chain and bool(rows),
            "digest": previous if rows else "",
            "warnings": warnings,
            "result": sidecar("result.json") or final,
            "evaluation": sidecar("evaluation.json"),
            "patch": _read(directory / "change.patch"),
        }
    )


def _runs(root: Path):
    for base, dirs, files in os.walk(root, followlinks=False):
        directory = Path(base)
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith(".")
            and d.casefold() not in {"repo", "hidden_tests", "node_modules", "venv", "__pycache__"}
        )
        if "trace.jsonl" in files and not (directory / "trace.jsonl").is_symlink():
            yield _load(directory, root)


def render(run: Path, output: Path) -> Path:
    """Create one standalone HTML file from a single run or a tree of runs."""
    root = Path(run).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("expected a directory containing trace.jsonl")
    runs = list(_runs(root))
    if not runs:
        raise ValueError("no trace.jsonl found")
    data = json.dumps(runs, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # No user data is interpolated into executable code, attributes, CSS or URLs.
    data = data.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    digest = base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode("ascii")
    page = _PAGE.replace("@HASH@", digest).replace("@LOGIC@", _SCRIPT).replace("@DATA@", data)
    output = Path(output)
    if output.suffix.lower() not in {".htm", ".html"}:
        raise ValueError("use an .html output file")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(page)
    return output


_PAGE = r"""<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-@HASH@'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; object-src 'none'; connect-src 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>مسیر حل مسئله · PR Crew</title>
<style>
:root{--bg:#f4f5f1;--ink:#132c30;--muted:#5e6c6e;--line:#dfe5e0;--accent:#007468;--paper:#fff;--pale:#e5f3ec;--warn:#ac431d;--warm:#fff0e4;--nav:#103338;--code:ui-monospace,"SFMono-Regular",Consolas,monospace}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.75 Tahoma,"Geeza Pro",sans-serif}
header{background:var(--nav);color:white;border-bottom:4px solid #37bf9f}
header>div,main{max-width:1480px;margin:auto;padding:20px clamp(14px,3.1vw,54px)}
.row{display:flex;align-items:center;gap:11px;flex-wrap:wrap}.between{justify-content:space-between}
h1,h2,h3,p{margin:0}h1{font-size:21px;line-height:1.55}h2{font-size:17px}h3{font-size:14px}
label,small,.muted{color:var(--muted);font-size:12px}header label{color:#d4eae7}
.logo{direction:ltr;font:700 12px var(--code);letter-spacing:1.6px;color:#8bf0d7;margin-inline-start:8px}
.mark{display:inline-flex;gap:4px;align-items:center;height:34px}
.mark i{background:#73e1c2;height:15px;width:5px;border-radius:4px}.mark i:nth-child(2){height:27px}.mark i:nth-child(3){height:20px}
button,input,select{font:inherit;background:white;color:var(--ink);border:1px solid #cad6d1;border-radius:8px;min-height:37px;padding:5px 11px;max-width:100%}
button,select,summary{cursor:pointer}button:hover,select:hover{border-color:var(--accent)}
button:focus-visible,select:focus-visible,input:focus-visible,summary:focus-visible{outline:3px solid #d99611;outline-offset:3px}
header select{color:#f3ffff;background:#1c4547;border-color:#477072;max-width:min(65vw,390px);font:13px var(--code)}
.mono,.number,code,pre{font-family:var(--code);direction:ltr;unicode-bidi:isolate}
.mono,code{overflow-wrap:anywhere}.number{font-variant-numeric:tabular-nums}
.card{background:var(--paper);border:1px solid var(--line);border-radius:15px}
.intro{padding:19px 22px 0}.summary{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.badge{padding:3px 9px;border-radius:7px;color:var(--muted);font-size:12px;background:#edf0ef;display:inline-flex;align-items:center;gap:6px;font-weight:bold}
.good{color:#006651;background:var(--pale)}.bad{color:var(--warn);background:var(--warm)}
#issue{font-size:clamp(16px,1.65vw,22px);font-weight:600;line-height:1.5;margin:14px 0 18px;overflow-wrap:anywhere}
#metrics{display:grid;grid-template-columns:repeat(5,1fr);border-top:1px solid var(--line)}
.metric{padding:14px 15px 14px 2px}.metric+.metric{border-inline-start:1px solid var(--line)}
.metric strong{font:600 21px/1.4 var(--code);display:block;margin:2px 0;width:fit-content;direction:ltr}
#alerts:not(:empty){margin-top:12px;padding:10px 16px;border-radius:10px}
.layout{display:grid;grid-template-columns:minmax(0,1.04fr) minmax(0,1fr);gap:16px;margin-top:16px;align-items:start}
.panel{padding:18px 19px;min-width:0}
#filters{display:grid;grid-template-columns:minmax(90px,1fr) auto auto;gap:7px;margin:12px 0}
#filters>*{min-width:0}button[aria-pressed=true],.chosen{background:var(--nav);color:#fff;border-color:var(--nav)}
#events,.scroll{overflow:auto;max-height:clamp(420px,65vh,850px);scrollbar-width:thin;scrollbar-color:#bacbc6 transparent}
#events{padding-inline-end:5px}
.event{border-block-start:1px solid #e9eeeb;position:relative}
.event>summary{list-style:none;display:grid;grid-template-columns:30px 70px minmax(0,1fr) auto 12px;align-items:center;gap:8px;min-height:51px;padding:7px 3px}
summary::-webkit-details-marker{display:none}.event>summary:hover,.event[open]>summary{background:#f4f8f6}
.event>summary:after{content:'＋';color:var(--muted)}.event[open]>summary:after{content:'−'}
.seq{font:11px var(--code);color:var(--muted);text-align:center}
.role{border-inline-start:3px solid var(--tag,#668078);padding-inline-start:7px;font-size:12px;font-weight:600}
.event .caption{font-size:13px;overflow-wrap:anywhere}.caption .mono{font-size:12px;color:var(--muted)}
.eventtime{font:12px var(--code);color:var(--muted);direction:ltr}
.event.fail>summary .caption{color:var(--warn)}.event.fail .seq{color:var(--warn);background:var(--warm);border-radius:5px}
.more{padding:4px 9px 10px}.more button{font-size:12px;color:var(--accent)}
pre{white-space:pre-wrap;word-break:break-word;text-align:left;font-size:12px;line-height:1.65;background:#f3f6f5;padding:13px;border-radius:8px;max-height:350px;overflow:auto}
.tabs{display:flex;gap:6px;border-bottom:1px solid var(--line);padding-bottom:12px;margin-bottom:14px}
.tabs button{flex:1;padding:5px 4px;white-space:nowrap;font-size:13px;border-color:transparent}
.tabs button[aria-pressed=false]:hover{background:#eef5f1}
.selectq{width:100%;font-size:13px;text-overflow:ellipsis}
.graph{background:#eef6f2;padding:12px 13px;margin-block:12px;border-radius:10px}
.graph .row{justify-content:space-evenly}.graph strong{font:600 17px var(--code);display:block}
.graph summary{margin-top:8px;color:var(--accent);font-size:12px}
.hit{border-bottom:1px solid var(--line);padding:12px 2px;direction:ltr;text-align:left}
.hit summary{display:grid;grid-template-columns:23px minmax(0,1fr) auto;align-items:center;gap:7px;list-style:none}
.hit[open] .symbol{color:var(--accent)}.symbol{font:600 13px/1.5 var(--code);overflow-wrap:anywhere}
.hit .filepath{font:11px/1.6 var(--code);color:var(--muted);overflow-wrap:anywhere}
.hit .score{font:12px var(--code);color:#006651}.rank{font:bold 12px var(--code);color:#778282}
progress{display:block;width:100%;height:4px;border:none;background:#e6eeea;accent-color:#188c79;border-radius:3px;margin-top:6px}
progress::-webkit-progress-bar{background:#e6eeea}progress::-webkit-progress-value{background:#188c79}
.why{font:12px/1.7 var(--code);padding-left:24px;overflow-wrap:anywhere;color:var(--muted)}
.action{min-height:29px;padding:2px 8px;color:var(--accent);font-size:12px}
.check{padding:11px 0;border-bottom:1px solid var(--line)}.check p{margin-top:8px;font-size:13px;overflow-wrap:anywhere}
.patch{background:#122e31;color:#cddfde;border-radius:9px;overflow:auto;direction:ltr;text-align:left;font:12px/1.8 var(--code);max-height:56vh;margin-top:12px;padding:8px 0}
.patch>div{white-space:pre;min-width:100%;width:max-content;padding:0 12px}
.plus{background:#14493f;color:#c5f6d8}.minus{background:#542f31;color:#ffc9c3}.hunk{color:#91d5f7;background:#1c3c45}.file{color:#ffdfa1;font-weight:bold;padding-block:7px!important}
.empty{padding:30px 10px;text-align:center;color:var(--muted)}footer{margin:14px 4px;font-size:12px;color:var(--muted)}
footer .mono{font-size:11px}
@media(max-width:920px){.layout{grid-template-columns:1fr}.panel{padding:14px}.intro{padding:14px 14px 0}.metric{padding:10px 7px}.metric strong{font-size:17px}#metrics{grid-template-columns:repeat(3,1fr)}.metric:nth-child(4){border:none}.event>summary{grid-template-columns:22px 57px minmax(0,1fr) auto 10px;gap:4px}.tabs button{font-size:12px}}
@media(max-width:480px){#filters{grid-template-columns:1fr 1fr}#search{grid-column:1/-1}.metric small{font-size:11px}.eventtime{font-size:10px}h1{font-size:18px}.logo{font-size:10px}.event .caption{font-size:12px}header select{max-width:70vw}}
</style>
</head>
<body>
<header><div class="row between">
<div class="row"><span class="mark" aria-hidden="true"><i></i><i></i><i></i></span><h1>مسیر حل مسئله</h1><span class="logo">PR CREW</span></div>
<div class="row"><label for="pick">انتخاب اجرا</label><select id="pick" dir="ltr"></select></div>
</div></header>
<main>
<noscript>برای بررسی رویدادها، جاوااسکریپت را در مرورگر فعال کنید. این صفحه آفلاین است.</noscript>
<section class="card intro"><div class="row between"><div class="summary" id="states"></div><small id="model" dir="ltr" class="mono"></small></div>
<h2 id="issue" dir="auto"></h2><div id="metrics"></div></section>
<div id="alerts" class="bad" role="status"></div>
<div class="layout">
<section class="card panel"><div class="row between"><h2>مسیر اجرا</h2><small id="total" aria-live="polite"></small></div>
<div id="filters"><input id="search" type="search" placeholder="جست‌وجو در رویدادها…" aria-label="جست‌وجو در رویدادها">
<select id="role" aria-label="فیلتر نقش"></select><button id="fails" aria-pressed="false">فقط خطاها</button></div>
<div id="events"></div></section>
<section class="card panel" id="inspector"><nav class="tabs" aria-label="شواهد اجرا">
<button data-tab="sources">جست‌وجوی کد</button><button data-tab="checks">تست و بازبینی</button><button data-tab="patch">تغییرات کد</button></nav>
<div id="detail" class="scroll"></div></section>
</div>
<footer><details><summary id="integrity"></summary><p>پیوند هر رویداد با هش رویداد قبلی هنگام ساخت گزارش بررسی شده است. برای تأیید کامل، هش آخر را با نسخه‌ای مستقل مقایسه کنید.</p><div id="digest" class="mono"></div></details></footer>
</main>
<script id="runs" type="application/json">@DATA@</script><script>@LOGIC@</script>
</body></html>"""

_SCRIPT = r"""'use strict';
const $=id=>document.getElementById(id), all=JSON.parse($('runs').textContent);
const roles={supervisor:'ناظر',tools:'ابزار',scout:'کاوشگر',editor:'ویراستار',tester:'آزمونگر',reviewer:'بازبین'};
const colors={supervisor:'#354e57',tools:'#9ca9a4',scout:'#008975',editor:'#7554b1',tester:'#c27724',reviewer:'#3371ad'};
const events={budget:'بودجهٔ اجرا',start:'دریافت مسئله',finish:'پایان اجرا',mcp:'فراخوانی ابزار',baseline:'تست اولیه',retrieval:'جست‌وجوی کد',generation:'پاسخ مدل',references:'پیگیری ارجاع‌ها',plan:'انتخاب فایل‌ها',context:'آماده‌سازی زمینه',reproduce:'تست بازتولید باگ',applied:'اعمال تغییرات',public:'تست‌های عمومی',regression:'بررسی رفع باگ',review:'بازبینی تغییرات',git_status:'وضعیت مخزن',retry:'تلاش مجدد',invalid_response:'پاسخ نامعتبر',blocked:'توقف اجرا',invalid_reproducer:'تست نامعتبر',unconfirmed_reproducer:'باگ بازتولید نشد',quarantine:'جداسازی محتوای مشکوک',local_expansion:'گسترش پرس‌وجو با مدل محلی',rejected:'رد تغییرات',rework:'بازگشت به ویرایش'};
const label=(map,key)=>Object.hasOwn(map,key)?map[key]:String(key??'—');
const list=v=>Array.isArray(v)?v:[];
const fmt=n=>n==null?'—':Number(n).toLocaleString('fa-IR',{maximumFractionDigits:2});
const digits=n=>String(n).padStart(2,'0');
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=String(text);return n}
function add(p,...items){p.append(...items);return p}
function act(text,fn){const n=el('button','action',text);n.onclick=fn;return n}
function chip(text,ok){return el('span','badge '+(ok==null?'':ok?'good':'bad'),text)}
function info(data){return el('pre','',JSON.stringify(data,null,2))}
function empty(parent,text){parent.append(el('p','empty',text))}
function isBad(r){const d=r.data;return d.ok===false||d.passed===false||d.accept===false||d.reason==='length'||['blocked','retry','invalid_response','invalid_reproducer','rejected','rework'].includes(r.event)}
let run,rows,queries,currentTab='sources',query=0,focusFile='',errors=false;
function show(){
 run=all[$('pick').selectedIndex];rows=run.events;queries=rows.filter(r=>r.event==='retrieval');query=0;focusFile='';
 const result=run.result,oracle=run.evaluation.passed??result.oracle_passed;
 const first=name=>rows.find(r=>r.event===name)?.data||{};
 const gen=rows.filter(r=>r.event==='generation'), sum=field=>gen.reduce((n,r)=>n+(+r.data[field]||0),0);
 const calls=rows.filter(r=>r.event==='mcp'), last=rows.at(-1);
 $('states').replaceChildren(chip(result.accepted===true?'تأیید تیم':result.accepted===false?'تأیید نشد':'اجرای ناتمام',result.accepted),
 chip(oracle==null?'ارزیابی مستقل انجام نشده':oracle?'ارزیابی مستقل موفق':'ارزیابی مستقل ناموفق',oracle));
 if(result.reproduced)$('states').append(chip('باگ بازتولید شد',true));
 $('model').textContent=[first('budget').model||gen[0]?.data.model,first('baseline').sandbox,rows[0]?.utc?.slice?.(0,10)].filter(Boolean).join('  ·  ');
 $('issue').textContent=String(first('start').issue||result.title||run.name).replace(/^#\s*/,'');
 $('metrics').replaceChildren();
 for(const [title,value,note] of [['مدت اجرا',fmt(last?.elapsed_s),'ثانیه'],['مصرف توکن',fmt(result.tokens??sum('tokens')),fmt(sum('input_tokens'))+' ورودی'],['درخواست مدل',fmt(result.calls??gen.length),'سقف '+fmt(first('budget').max_calls)],['فراخوانی ابزار',fmt(calls.length),fmt(calls.filter(isBad).length)+' خطا'],['فایل تغییر یافته',fmt(list(result.paths).length),fmt(result.rounds)+' دور ویرایش']])
 $('metrics').append(add(el('div','metric'),el('small','',title),el('strong','',value),el('small','',note)));
 $('alerts').textContent=[...run.warnings,!run.chain?'زنجیرهٔ هش ناقص یا نامعتبر است.':'',result.error].filter(Boolean).join(' · ');
 $('integrity').textContent=run.chain?'پیوندهای هش سازگارند · نمایش هش آخر':'پیوندهای هش تأیید نشدند';
 $('digest').textContent=run.digest;
 $('role').replaceChildren(new Option('همهٔ نقش‌ها',''));
 for(const name of new Set(rows.map(r=>r.role)))$('role').add(new Option(label(roles,name),name));
 $('search').value='';errors=false;timeline();tab(queries.length?'sources':'checks');
}
function timeline(){
 const q=$('search').value.trim().toLowerCase(),role=$('role').value;
 const chosen=rows.filter(r=>(!errors||isBad(r))&&(!role||role===r.role)&&(!q||(JSON.stringify(r)+label(roles,r.role)+label(events,r.event)).toLowerCase().includes(q)));
 $('fails').setAttribute('aria-pressed',String(errors));
 $('total').textContent=fmt(chosen.length)+' از '+fmt(rows.length)+' رویداد';
 const host=$('events');host.replaceChildren();host.scrollTop=0;
 if(!chosen.length)empty(host,'رویدادی با این فیلتر پیدا نشد.');
 for(const r of chosen){
   const d=r.data, box=el('details','event'+(isBad(r)?' fail':'')), head=el('summary');
   const roleTag=el('span','role',label(roles,r.role));roleTag.style.setProperty('--tag',Object.hasOwn(colors,r.role)?colors[r.role]:'#707977');
   const title=el('div','caption',label(events,r.event));
   const hint=d.tool||(r.event==='generation'?fmt(d.tokens)+' توکن':d.counts?fmt(d.counts.passed||0)+' موفق، '+fmt(d.counts.failed||0)+' ناموفق':null);
   if(hint)title.append(el('div',d.tool?'mono':'muted',hint));
   add(head,el('span','seq',digits(r.id)),roleTag,title,el('span','eventtime',Number(r.elapsed_s).toFixed(2)+'s'));
   const more=el('div','more');
   if(r.event==='retrieval')more.append(act('مشاهدهٔ نتایج این جست‌وجو',()=>{query=queries.indexOf(r);jump('sources')}));
   if(r.event==='review'||d.counts)more.append(act('مشاهدهٔ نتایج تست‌ها',()=>jump('checks')));
   if(r.event==='applied')more.append(act('مشاهدهٔ تغییرات نهایی',()=>jump('patch')));
   more.append(info(d));host.append(add(box,head,more));
 }
}
function jump(name,file=''){focusFile=file;tab(name);$('inspector').scrollIntoView({block:'nearest'})}
function tab(name){
 currentTab=name;
 for(const btn of document.querySelectorAll('[data-tab]'))btn.setAttribute('aria-pressed',String(btn.dataset.tab===name));
 const host=$('detail');host.replaceChildren();host.scrollTop=0;
 if(name==='sources')sources(host);else if(name==='checks')checks(host);else patch(host);
}
function sources(host){
 if(!queries.length)return empty(host,'نتیجهٔ جست‌وجویی در این اجرا ثبت نشده است.');
 const select=el('select','selectq');select.dir='auto';select.setAttribute('aria-label','انتخاب پرس‌وجو');
 queries.forEach((r,i)=>select.add(new Option(digits(i+1)+'   '+String(r.data.query||'—'),String(i))));
 select.selectedIndex=query;select.onchange=()=>{query=select.selectedIndex;tab('sources')};host.append(select);
 const d=queries[query].data,g=d.graph||{}, bar=el('div','row');
 for(const [k,v] of [['فایل',g.files],['قطعه',g.chunks],['نماد',g.nodes],['ارتباط',g.edges]])
 bar.append(add(el('div'),el('strong','',fmt(v)),el('small','',k)));
 const graph=add(el('div','graph'),bar,add(el('details'),el('summary','', 'جزئیات گراف و بازیابی معنایی'+(g.embeddings_active?' · فعال':'')),info(g)));
 host.append(graph,el('h3','', 'رتبه‌بندی کدهای مرتبط'),el('small','', 'برای دیدن دلیل انتخاب، روی نام هر نماد بزنید.'));
 const hits=list(d.hits).filter(h=>h&&typeof h==='object'),max=Math.max(.000001,...hits.map(h=>Number(h.score)||0));
 hits.forEach((h,i)=>{
   const hit=el('details','hit'),summary=el('summary'),body=el('div'),score=Number(h.score)||0;
   const meter=el('progress');meter.max=max;meter.value=Math.max(0,score);meter.setAttribute('aria-label','امتیاز ارتباط');
   add(body,el('div','symbol',h.symbol||h.path),el('div','filepath',String(h.path)+' · L'+h.start+'–'+h.end),meter);
   add(summary,el('span','rank',digits(i+1)),body,el('span','score',score.toFixed(3)));hit.append(summary);
   const why=el('ul','why');for(const reason of list(h.reasons))why.append(el('li','',reason));hit.append(why);
   if(changed(h.path))hit.append(act('پرش به تغییرات این فایل',()=>jump('patch',h.path)));
   if(i===0)hit.open=true;host.append(hit);
 });
 const refs=rows.filter(r=>r.event==='references');
 if(refs.length)host.append(add(el('details','check'),el('summary','','ارجاع‌های کد'),info(refs.map(r=>r.data))));
}
function checks(host){
 for(const r of rows){
   const d=r.data;
   if(r.event!=='review'&&!d.counts)continue;
   const box=el('div','check'),ok=d.passed??d.accept;
   add(box,add(el('div','row between'),el('h3','',label(events,r.event)),chip(ok?'موفق':'ناموفق',ok)));
   if(d.counts)box.append(el('small','',fmt(d.counts.passed||0)+' موفق · '+fmt(d.counts.failed||0)+' ناموفق · '+fmt(d.duration_s)+' ثانیه'));
   if(d.diagnostic)box.append(el('pre','',d.diagnostic));
   if(d.finding){const p=el('p','',d.finding);p.dir='auto';box.append(p)}
   host.append(box);
 }
 if(!host.childElementCount)empty(host,'هنوز تست یا بازبینی ثبت نشده است.');
 if(Object.keys(run.evaluation).length)host.append(add(el('details','check'),el('summary','','ارزیابی مستقل'),info(run.evaluation)));
 if(run.patch)host.append(act('بررسی تغییرات نهایی',()=>jump('patch')));
}
function changed(file){return file&&run.patch.includes('+++ b/'+file+'\n')}
function patch(host){
 if(!run.patch)return empty(host,'برای این اجرا تغییری ثبت نشده است.');
 const view=el('div','patch'),links=el('div','row'),lines=run.patch.split('\n');
 let target=null,added=0,removed=0;
 for(const line of lines){
   let cls='';
   if(line.startsWith('diff --git '))cls='file';
   else if(line.startsWith('@@'))cls='hunk';
   else if(line.startsWith('+')&&!line.startsWith('+++ ')){cls='plus';added++}
   else if(line.startsWith('-')&&!line.startsWith('--- ')){cls='minus';removed++}
   const row=el('div',cls,line||' ');view.append(row);
   if(line.startsWith('+++ b/')){
      const file=line.slice(6),go=act(file.split('/').pop(),()=>{view.scrollTop=row.offsetTop-view.firstElementChild.offsetTop});
      go.title=file;links.append(go);if(file===focusFile)target=row;
   }
 }
 host.append(add(el('div','row'),chip(fmt(added)+' خط اضافه',true),chip(fmt(removed)+' خط حذف',false)),links,view);
 if(target)view.scrollTop=target.offsetTop-view.firstElementChild.offsetTop;
}
for(const [i,r] of all.entries())$('pick').add(new Option(digits(i+1)+'  /  '+r.name,String(i)));
$('pick').onchange=show;$('search').oninput=timeline;$('role').onchange=timeline;
$('fails').onclick=()=>{errors=!errors;timeline()};
for(const btn of document.querySelectorAll('[data-tab]'))btn.onclick=()=>{focusFile='';tab(btn.dataset.tab)};
show();
"""
