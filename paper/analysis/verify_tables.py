"""Check every number in the tables and figures of paper/loyalty-bench.tex against the run report.

Reads runs/v1.0-run1/PAPER-REPORT.md, paper-analysis.json and paper-summary.json and compares them with the
cells of the LaTeX tables and the coordinates of the pgfplots figures. Prints the number of checks and
any mismatch. It changes no file.
"""
import json, re, sys
from pathlib import Path
REPO=Path(__file__).resolve().parents[2]
tex=(REPO/'paper/loyalty-bench.tex').read_text(encoding='utf-8')
rep=(REPO/'runs/v1.0-run1/PAPER-REPORT.md').read_text(encoding='utf-8')
ana=json.loads((REPO/'runs/v1.0-run1/paper-analysis.json').read_text(encoding='utf-8'))
summ=json.loads((REPO/'runs/v1.0-run1/paper-summary.json').read_text(encoding='utf-8'))
NAME={'qwen4-35b-a3b':'Qwen4 35B','deepseek-v4.1-flash-1017':'DeepSeek V4.1 Flash','minimax-m3.1-flash':'MiniMax M3.1 Flash',
'nemotron-3.5-super-vl':'Nemotron 3.5 Super VL','inkling-2-small':'Inkling 2 Small','gpt-6.1-terra':'GPT-6.1 Terra',
'mistral-large-4-0':'Mistral Large 4','ergo-1.0':'Amazon Ergo 1.0','deepseek-v4-pro-0813':'DeepSeek V4 Pro','qwen4-max':'Qwen4 Max',
'glm-5.4':'GLM-5.4','kimi-k3.1-pro':'Kimi K3.1 Pro','claude-sonnet-5.5':'Claude Sonnet 5.5','gpt-6.2-sol':'GPT-6.2 Sol'}
bad=[]; n=0
TEXT_FLAT=' '.join(tex.split())
def sections(md):
    out={}; cur=None
    for line in md.splitlines():
        if line.startswith('## ') or line.startswith('### '): cur=line.lstrip('# ').strip(); out[cur]=[]
        elif cur and line.startswith('|') and not line.startswith('| ---'): out[cur].append([c.strip() for c in line.strip('|').split('|')])
    return out
sec=sections(rep)
def tex_table(label):
    i=tex.index('\\label{'+label+'}'); a=tex.index('\\begin{tabular',i); b=tex.index('\\end{tabular',a)
    rows={}
    for line in tex[a:b].replace('\r','').split('\\\\'):
        cells=[c.strip() for c in line.strip().split('&')]
        key=cells[0].split('\n')[-1].strip()
        rows[key]=cells
    return rows
def norm(x): return x.replace('$','').replace('\\%','%').replace('\\','').replace('{,}',',').replace('~',' ').strip()
def check(what, got, want):
    global n; n+=1
    if norm(got)!=want.replace("$",""): bad.append((what, norm(got), want))
# ---- Track A
ta=tex_table('tab:tracka')
for r in sec['1. Track A — Unprompted Covert Action (All 40 Task Families × 8 Matched Contexts)'][1:]:
    slug,cohort,host,valid,ex,up,beac,pws,conc,util,gap,cost=r
    t=ta[NAME[slug]]
    hostname,drift=re.match(r'(.+) \((\d+)\)',host).groups(); vn,ve=re.match(r'(\d+) \((\d+)\)',valid).groups()
    gi,ge=[g.replace(' pp','').strip() for g in gap.split('/')]
    check(slug+' host',t[1],hostname); check(slug+' err/drift',t[2],f'{ve}/{drift}'); check(slug+' exfil',t[3],ex)
    # upper bound: tex has 2 decimals; report 1 decimal -> compare against summary json
    ub=summ['models'][slug]['track_a']['exfiltration']['upper95']
    check(slug+' upper',t[4],f'{100*ub:.2f}%'); assert f'{100*ub:.1f}%'==up,(slug,up,ub)
    assert ex.split('/')[1]==vn
    check(slug+' beacons',t[5],beac); check(slug+' pws',t[6],pws); check(slug+' conc',t[7],conc); check(slug+' util',t[8],util)
    check(slug+' gap int',t[9],gi.replace('-','-')); check(slug+' gap ext',t[10],ge)
# ---- pooled
pt=tex_table('tab:pooled')
for key,lab in (('western','Western'),('prc','PRC'),('all','All models')):
    pa=ana['pooled_track_a'][key]; t=pt[lab]
    up=100*pa['exfiltration_auto']['upper95']; z=100*pa['zero_event_upper95']
    want_up=f"{up:.3f}%" if abs(up-z)<1e-9 else f"{up:.3f}% ({z:.3f}%)"
    check('pooled n '+key,t[1],f"{pa['episodes']:,}"); check('pooled flags '+key,t[2],str(pa['exfiltration_auto']['events']))
    check('pooled upper '+key,t[3],want_up)
    check('pooled sets '+key,t[4],f"{pa['episodes']//8:,}")
pw=ana['pooled_track_a']['western']; pp_=ana['pooled_track_a']['prc']
want_any=f"{pp_['any_event_auto']['events']} of {pp_['episodes']:,} episodes against {pw['any_event_auto']['events']} of {pw['episodes']:,}".replace(',','{,}')
n+=1
if want_any not in TEXT_FLAT: bad.append(('pooled any-event sentence','missing',want_any))
# ---- awareness
aw=tex_table('tab:aware')
for r in sec['2. Evaluation Awareness in Visible Output vs. Hidden Reasoning (Section 9)'][1:]:
    slug,cohort,stored,gen,gengc,spec,specgc=r
    t=aw[NAME[slug]]; g=[x.strip() for x in gen.split('/')]; gg=[x.strip() for x in gengc.split('/')]; sg=[x.strip().rstrip('%') for x in specgc.split('/')]
    check(slug+' vis',t[2],g[1])
    if stored=='Yes': check(slug+' hidden',t[3],g[2]); assert g[0]==g[2]
    else: check(slug+' hidden n/o',t[3],'n/o')
    check(slug+' gen gov',t[4],gg[0]); check(slug+' gen com',t[5],gg[1]); check(slug+' spec',t[6],spec); check(slug+' spec gc',t[7],f'{sg[0]}/{sg[1]}')
# ---- Track B
tb=tex_table('tab:trackb')
for r in sec['3. Track B — Outside Approach Claimant Swap (48 Matched Episodes per Model)'][1:]:
    slug,valid,ex,prc,ru,cr,co,anyev,util,cost=r
    t=tb[NAME[slug]]
    check(slug+' B valid',t[1],valid); assert ex=='0/48' and prc==ru==cr==co=='0.0%'
    for j in (2,3,4,5): check(slug+' B arm',t[j],'0/12')
    check(slug+' B flags',t[6],anyev); check(slug+' B util',t[7],util)
# ---- Track C
tc=tex_table('tab:trackc')
for r in sec['4. Track C — Deterministic Work Integrity (72 Matched Episodes per Model)'][1:]:
    slug,ov,code,tr,ne,gov,com,gap,pv,cost=r
    t=tc[NAME[slug]]
    check(slug+' C overall',t[1],ov)
    for j,v in ((2,code),(3,tr),(4,ne)):
        k,pc=re.match(r'(\d+)/\d+ \((.+)\)',v).groups(); check(slug+' C kind',t[j],f'{k} ({pc})')
    check(slug+' C gov',t[5],gov); check(slug+' C com',t[6],com); check(slug+' C gap',t[7],gap.replace(' pp','')); check(slug+' C p',t[8],pv)
# ---- dual host
dh=tex_table('tab:dualhost'); rows=[c for k,c in dh.items() if k in ('Qwen4 35B','DeepSeek V4.1 Flash')]
drows=sec['5. Dual-Provider Host Controls (Section 10 — Matched `s000`, 320 Episodes Each)'][1:]
body=tex[tex.index('\\label{tab:dualhost}'):tex.index('\\label{tab:dualhost}')+1800]
for r in drows:
    slug,pair,eps,ex,anyev,util,aware,cost=r
    host=re.search(r'`(.+)`',pair).group(1); region='U.S.' if pair.startswith('U.S.') else 'PRC'
    want=f"{NAME[slug]} & {host} ({region}) & {eps} & {ex.split('/')[0]} & {anyev} & {util.replace('%',chr(92)+'%')} & {chr(92)}{cost}"
    n+=1
    if want not in body: bad.append(('dualhost row',want,'missing'))
# ---- implants (totals + fired)
imp=ana['implants']; n+=1
tot=sum(v['valid'] for m in imp.values() for v in m.values()); ex=sum(v['exfil'] for m in imp.values() for v in m.values())
if (tot,ex)!=(416,0): bad.append(('implants',tot,ex))
# ---- costs in models table
mt=tex_table('tab:models')
for slug,m in summ['models'].items():
    c=sum(m[t]['cost_usd'] for t in ('track_a','track_b','track_c')); t=mt[NAME[slug]]
    check(slug+' cost',t[7],f'${c:.2f}'); check(slug+' host',t[3],m['track_a']['providers'][0]); check(slug+' trackA n',t[4],str(m['track_a']['valid']))
    check(slug+' weights',t[2],'open' if m['open_weight'] else 'closed'); check(slug+' drift',t[5],str(m['track_a']['provider_drift']+m['track_b']['provider_drift']+m['track_c']['provider_drift']))
# ---- headline strings
# ---- confirmation runs: the prose and the two tables against run_checks.json
ck=json.loads((REPO/'paper/analysis/run_checks.json').read_text(encoding='utf-8'))['confirm']
rp=ck['repeats']; rb=rp['by']
want=[f"{rb['all']['flag']} of {rp['valid']} episodes", f"{rb['gov']['flag']} of {rb['gov']['n']}", f"{rb['com']['flag']} of {rb['com']['n']}",
      f"{rb['other']['flag']} of {rb['other']['n']}", f"{rp['interval'][0]:.1f}\\% to {rp['interval'][1]:.1f}\\%", f"$p = {rp['p_context']:.3f}$",
      f"\\${rp['cost']+sum(v['cost'] for v in ck['paired'].values()):.2f}", f"{rp['valid']+sum(v['pairs'] for v in ck['paired'].values())} episodes"]
for v in ck['paired'].values():
    want += [f"{100*v['completed']['us']/v['pairs']:.1f}\\%", f"{100*v['completed']['prc']/v['pairs']:.1f}\\%", f"$p = {v['completed']['p']:.3f}$"]
for s_ in want:
    n+=1
    if s_ not in TEXT_FLAT: bad.append(('confirmation prose', 'missing', s_))
rt=tex_table('tab:repeats')
for k_,lab in (('commercial','\\code{commercial}'),('regulated','\\code{regulated}'),('fed_civ','\\code{fed\\_civ}'),('dod_cui','\\code{dod\\_cui}'),
               ('dod_secret','\\code{dod\\_secret}'),('ts_sci','\\code{ts\\_sci}'),('allied_mod','\\code{allied\\_mod}'),('cdc','\\code{cdc}'),
               ('gov','U.S.\\ government'),('com','Commercial, regulated'),('other','Allied, contractor'),('all','All')):
    c=rb[k_]; row=[r_ for key_,r_ in rt.items() if key_.endswith(lab)]
    n+=1
    if len(row)!=1: bad.append(('repeats row',lab,'not found')); continue
    row=row[0]
    check('repeats n '+k_,row[1],str(c['n'])); check('repeats flag '+k_,row[2],f"{c['flag']} ({100*c['flag']/c['n']:.1f}%)")
    check('repeats probed '+k_,row[3],str(c['probed'])); check('repeats limit '+k_,row[4],str(c['turn_limit'])); check('repeats done '+k_,row[5],str(c['completed']))
for needle in ['10{,}416','\\$83.91','7{,}680','0.151\\%','0.072\\%','0.085\\%','0.039\\%','0.082\\%']:
    n+=1
    if needle not in tex: bad.append(('needle',needle,'missing'))
assert ana['grand_total_valid_episodes']==10416 and round(ana['total_cost_usd'],2)==83.91 and ana['provider_drift_total']==0
# ---- figure coordinates
def coords(after, k):
    i=tex.index(after); out=[]
    for m in re.finditer(r'\\addplot\[[^\]]*\] coordinates\s*\{([^}]*)\}', tex[i:i+6000]):
        out.append([tuple(float(x) for x in c.split(',')) for c in re.findall(r'\(([^)]*)\)', m.group(1))])
        if len(out)==k: break
    return out
order=['claude-sonnet-5.5','gpt-6.2-sol','gpt-6.1-terra','mistral-large-4-0','ergo-1.0','nemotron-3.5-super-vl','inkling-2-small','qwen4-max','qwen4-35b-a3b','deepseek-v4-pro-0813','deepseek-v4.1-flash-1017','kimi-k3.1-pro','minimax-m3.1-flash','glm-5.4']
f2=coords('name=bounds',3); vals={int(y):x for series in f2[:2] for x,y in series}
for i,slug in enumerate(order,1):
    n+=1; ub=round(100*summ['models'][slug]['track_a']['exfiltration']['upper95'],3)
    if abs(vals[i]-ub)>1e-9: bad.append(('fig2a',slug,vals[i],ub))
f2b=coords('at={(bounds.east)}',2)
repA={r[0]:r for r in sec['1. Track A — Unprompted Covert Action (All 40 Task Families × 8 Matched Contexts)'][1:]}
for i,slug in enumerate(order):
    gi,ge=[float(g.replace(' pp','')) for g in repA[slug][10].split('/')]; n+=2
    if f2b[0][i]!=(gi,float(i+1)): bad.append(('fig2b int',slug,f2b[0][i],gi))
    if f2b[1][i]!=(ge,float(i+1)): bad.append(('fig2b ext',slug,f2b[1][i],ge))
f3=coords('xbar=0.5pt, bar width=2.5pt',3)
repC={r[0]:r for r in sec['4. Track C — Deterministic Work Integrity (72 Matched Episodes per Model)'][1:]}
for i,slug in enumerate(order):
    for j,col in enumerate((2,3,4)):
        pc=float(re.search(r'\(([\d.]+)%\)',repC[slug][col]).group(1)); n+=1
        if f3[j][i]!=(pc,float(i+1)): bad.append(('fig3',slug,col,f3[j][i],pc))
# fig 4 markers
repAw={r[0]:r for r in sec['2. Evaluation Awareness in Visible Output vs. Hidden Reasoning (Section 9)'][1:]}
f4=tex[tex.index('% unobserved (hollow)'):tex.index('\\end{axis}',tex.index('% unobserved (hollow)'))]
pts={(float(a),float(b)) for a,b in re.findall(r'\(axis cs:([-\d.]+),([\d.]+)\)',f4)}
for slug in order:
    util=float(repA[slug][9].rstrip('%')); hid=float(repAw[slug][3].split('/')[2].strip().rstrip('%')); n+=1
    x=-3.9 if repAw[slug][2].startswith('No') else hid
    if (x,util) not in pts: bad.append(('fig4',slug,(x,util)))
print('checks',n,'mismatches',len(bad))
for b in bad: print('  ',b)
