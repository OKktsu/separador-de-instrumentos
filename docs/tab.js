// Desenha a tablatura/partitura. Usado pela mesa e pela janela separada.
const INK='#16212a',PAPER='#fbfaf4',LINE='#8a979e';
function tabInfo(d){return d.total?`${d.nome}, cerca de ${d.bpm} bpm${d.swing?', com swing':''}`:`Não achei notas de ${d.nome.toLowerCase()} nesta música.`}
function Tablatura(box,onSeek,head){
  let d=null,rows=[],line=null,geo=null,lit=-1,last=0;
  const sheet=document.createElement('div');sheet.className='folha';box.replaceChildren(sheet);
  if(!head){head=document.createElement('p');head.className='tinfo';box.prepend(head)}
  const G=8;
  let M=[];
  // d.compassos[i]: div (como cada batida se divide), v (vozes, 24 partes por batida), h (hora real de cada nota), a (acordes).
  const bat=()=>d.inst.startsWith('drums'),rit=()=>d.pautas[0].tipo==='ritmo';
  const TRACO={12:1,18:1,8:1,6:2,9:2,4:2,3:3},PONTO=[9,18,36,72],PAUSA={3:'\u{1D140}',4:'\u{1D13F}',6:'\u{1D13F}',9:'\u{1D13F}',8:'\u{1D13E}',12:'\u{1D13E}',18:'\u{1D13E}',16:'\u{1D13D}',24:'\u{1D13D}',36:'\u{1D13D}'};
  // Relógio de cada compasso: o cursor passa em cima de cada nota na hora em que ela soa.
  function relogio(){
    const C=d.compassos,ini=C.map(c=>c.h?.[0]?.[0]===0?c.h[0][1]:c.t[0]);
    M=C.map((c,i)=>{
      const f=i+1<C.length?ini[i+1]:c.t[4],h=(c.h||[]).filter(q=>q[0]>0&&q[1]>ini[i]+.005&&q[1]<f-.005);
      for(const k of [1,2,3])if(!h.some(q=>Math.abs(q[0]-k*24)<12))h.push([k*24,c.t[k]]);
      const P=[[0,ini[i]]];for(const q of [...h.sort((a,b)=>a[0]-b[0]),[96,Math.max(f,ini[i]+.05)]])if(q[1]>P.at(-1)[1])P.push(q);
      return{P,t:ini[i]};
    });
  }
  function draw(){
    const W=sheet.clientWidth;if(!d||!W)return;
    head.textContent=tabInfo(d);if(!d.total){sheet.replaceChildren();line=null;return}
    const N=d.cordas.length,left=bat()?92:rit()?20:46,C=d.compassos,px=rit()?40:bat()?54:60;
    const L=d.bemol?[0,1,1,2,2,3,4,4,5,5,6,6]:[0,0,1,1,2,3,3,4,4,5,5,6],alt=m=>[1,3,6,8,10].includes(m%12);
    // Batida com mais notas ganha mais largura; cada linha leva quantos compassos couberem.
    const larg=C.map(c=>c.div.map((q,b)=>{const n=c.v.some(v=>v.filter(e=>e.n&&e.s>=b*24&&e.s<b*24+24).length>1);return px*(n?{4:1,3:1,6:1.4,8:1.6}[q]:.62)}));
    const linhas=[];let at=[],soma=0;
    larg.forEach((l,i)=>{const w=l.reduce((a,b)=>a+b)+24;if(at.length&&(soma+w>W-left-14||at.length>=(rit()?4:5))){linhas.push(at);at=[];soma=0}at.push(i);soma+=w});if(at.length)linhas.push(at);
    // Altura de cada nota na pauta: 0 é a linha de baixo, 8 a de cima.
    const degrau=(p,m)=>{if(p.tipo==='bat')return{36:1,38:5,42:9}[m];const w=m+(p.tipo.endsWith('8')?12:0);return 7*(Math.floor(w/12)-1)+L[w%12]-(p.tipo[0]==='f'?18:30)};
    // Cada linha ganha só o espaço que as notas agudas e graves dela pedem.
    const linha=l=>{
      let y=rit()?4:30,baixo=0;const st=d.pautas.map((p,i)=>{
        const n=p.tipo==='tab'?N:p.tipo==='ritmo'?1:5,gap=p.tipo==='tab'?13:G;let up=0,dn=0;
        if(p.tipo==='ritmo'){up=64;dn=8}
        else if(p.tipo==='bat'){up=42;dn=10}
        else if(p.tipo!=='tab')for(const k of l)for(const e of C[k].v[p.voz])if(e.n){const g=e.n.map(z=>degrau(p,z.m)),a=Math.min(...g),b=Math.max(...g);up=Math.max(up,(b-8)*G/2+38);dn=Math.max(dn,-a*G/2+38);if((a+b)/2<4)dn=Math.max(0,-a*G/2+8,dn-30);}
        if(!i&&!rit()&&l.some(k=>C[k].a))up=Math.max(18,up)+26;
        y+=i?Math.max(p.tipo==='tab'?28:36,baixo+up+6):Math.max(18,up);baixo=dn;const o={...p,up,n,gap,y,h:(n-1)*gap};y+=o.h;return o});
      return{st,top:st[0].y-(rit()?30:0),end:y+(rit()?14:0),H:y+Math.max(24,baixo+8)};
    };
    rows=[];let html='',Y=0;const R=[],f=v=>v.toFixed(1);
    if(d.diagramas?.length){const q=desenhos(W);html=q.s;Y=q.h}
    linhas.forEach((l,r)=>{
      let s='';const{st,top,end,H}=linha(l);R.push({y:Y,H,top,end});Y+=H;
      const ln=(x1,y1,x2,y2,w=1,c=INK)=>s+=`<path d="M${f(x1)} ${f(y1)}L${f(x2)} ${f(y2)}" stroke="${c}" stroke-width="${w}"/>`;
      const tx=(x,y,t,z,a='middle',c='',k=INK)=>s+=`<text x="${f(x)}" y="${f(y)}" font-size="${z}" text-anchor="${a}" fill="${k}" class="${c}">${t}</text>`;
      const pede=l.map(i=>larg[i].reduce((a,b)=>a+b)),cheia=pede.reduce((a,b)=>a+b)+24*l.length,ult=r===linhas.length-1,z=Math.min(ult?1.25:9,(W-left-14-24*l.length)/(cheia-24*l.length)),xe=left+l.reduce((a,_,j)=>a+pede[j]*z+24,0);
      ln(8,top+(rit()?16:0),8,end,1.5);
      for(const p of st){
        for(let i=0;i<p.n;i++)ln(8,p.y+i*p.gap,xe,p.y+i*p.gap,1,LINE);
        if(p.tipo==='tab')[...'TAB'].forEach((c,i)=>tx(20,p.y+p.h/2-10+i*15,c,15));
        else if(p.tipo==='bat'){['Prato','Caixa','Bumbo'].forEach((c,i)=>{const yy=p.y+[-4,12,28][i];s+=`<rect x="10" y="${yy-8}" width="44" height="16" fill="${PAPER}"/>`;tx(50,yy+5,c,15,'end')});ln(66,p.y+G,66,p.y+3*G,4);ln(73,p.y+G,73,p.y+3*G,4)}
        else if(p.tipo!=='ritmo')p.tipo[0]==='f'?tx(24,p.y+26,'\u{1D122}',30,'middle','mu'):tx(24,p.y+27,'\u{1D11E}',34,'middle','mu');
      }
      const tie=st.map(()=>null);let x0=left;
      l.forEach((n,k)=>{
        const c=C[n],bx=[x0+16];larg[n].forEach(w=>bx.push(bx.at(-1)+w*z));
        const X=q=>{const b=Math.min(3,Math.floor(q/24));return q>=96?bx[4]+24:bx[b]+(q-b*24)/24*(bx[b+1]-bx[b])},mw=bx[4]+8-x0;
        rows.push({n,r,x0,X});tx(x0+3,rit()?st[0].y+22:16,n+1,13,'start','','#4c616d');ln(x0+mw,top+(rit()?16:0),x0+mw,end);
        for(const a of c.a||[])tx(X(a.s)-6,rit()?st[0].y-30:st[0].y-st[0].up+16,a.n,rit()?26:20,'start');
        st.forEach((p,i)=>{
          const acc={},ev=c.v[p.voz],hs=new Map(),mid=p.y+2*G;
          if(p.tipo==='tab'){for(const e of ev)if(e.n&&!e.de)for(const q of e.n){const x=X(e.s),yy=p.y+(N-1-q.c)*p.gap,b=String(q.f).length*8+3;s+=`<rect x="${f(x-b/2)}" y="${yy-7}" width="${b}" height="14" fill="${PAPER}"/>`;tx(x,yy+6,q.f,17)}return}
          const base=p.tipo[0]==='f'?18:30,by=p.y+4*G,rt=p.tipo==='ritmo',bt=p.tipo==='bat',ry=rt?p.y:mid;
          // Colcheias e menores da mesma batida andam ligadas por uma barra.
          const grupos=[];let g=null;
          for(const e of ev){
            if(!e.n){g=null;continue}
            hs.set(e,rt?[{e:0,y:p.y}]:e.n.map(q=>{const w=q.m+(p.tipo.endsWith('8')?12:0),h=degrau(p,q.m);return{w,q:h+base,e:h,y:by-h*G/2}}).sort((a,b)=>a.e-b.e));
            const b=Math.floor(e.s/24);if(TRACO[e.d]&&g&&g.b===b)g.l.push(e);else{g={b,l:[e]};grupos.push(g);if(!TRACO[e.d])g=null}
          }
          for(const e of ev)if(!e.n){
            const cheio=e.d===96,rx=cheio?x0+mw/2:X(e.s);
            if(e.d>=48)s+=`<rect x="${f(rx-6)}" y="${cheio?(rt?ry:p.y+G):ry-5}" width="12" height="5" fill="${INK}"/>`;else tx(rx,ry+9,PAUSA[e.d],26,'middle','mu');
            if(PONTO.includes(e.d))s+=`<circle cx="${f(rx+11)}" cy="${ry-4}" r="1.8"/>`;
          }
          for(const{l:es,b}of grupos){
            const all=es.flatMap(e=>hs.get(e)),up=rt||bt||all.reduce((a,h)=>a+h.e,0)/all.length<4,ys=all.map(h=>h.y),yb=up?Math.min(...ys)-28:Math.max(...ys)+28,sx=e=>X(e.s)+(up?5:-5),lig=es.length>1;
            for(const e of es){
              const x=X(e.s),H=hs.get(e),aberta=e.d>=48;let col=0;
              H.forEach((h,j)=>{
                if(rt){s+=aberta?`<path d="M${f(x-6)} ${h.y+6}L${f(x+2)} ${h.y-6}h5l-8 12z" fill="${PAPER}" stroke="${INK}" stroke-width="1.6"/>`:`<path d="M${f(x-5)} ${h.y+7}L${f(x+5)} ${h.y-7}" stroke="${INK}" stroke-width="4"/>`}
                else if(bt&&h.e===9){ln(x-4.5,h.y-4.5,x+4.5,h.y+4.5,1.8);ln(x-4.5,h.y+4.5,x+4.5,h.y-4.5,1.8)}
                else{
                  const hx=j&&h.e-H[j-1].e===1&&!H[j-1].s?(h.s=1,x+10):x;
                  for(let q=-2;q>=h.e;q-=2)ln(hx-9,by-q*G/2,hx+9,by-q*G/2);for(let q=10;q<=h.e;q+=2)ln(hx-9,by-q*G/2,hx+9,by-q*G/2);
                  s+=`<ellipse cx="${f(hx)}" cy="${h.y}" rx="5.6" ry="4" transform="rotate(-18 ${f(hx)} ${h.y})" fill="${aberta?PAPER:INK}" stroke="${INK}" stroke-width="1.6"/>`;
                  const a=alt(h.w)?(d.bemol?'\u266D':'\u266F'):'\u266E';
                  if(!bt&&!e.de&&(alt(h.w)?acc[h.q]!==a:acc[h.q]&&acc[h.q]!==a))tx(x-12-(col++%2)*8,h.y+5,a,17,'middle','mu');
                  if(!bt&&(alt(h.w)||acc[h.q]))acc[h.q]=a;
                }
                if(PONTO.includes(e.d))s+=`<circle cx="${f(x+10)}" cy="${h.y-(h.e%2?0:3)}" r="1.8"/>`;
                if(e.de&&tie[i]!=null)s+=`<path d="M${f(tie[i])} ${h.y+(up?8:-8)}Q${f((tie[i]+x)/2)} ${h.y+(up?16:-16)} ${f(x)} ${h.y+(up?8:-8)}" fill="none" stroke="${INK}" stroke-width="1.4"/>`;
              });
              if(e.d<96&&!rt){
                const y1=up?H[0].y:H.at(-1).y,y2=lig?yb:up?H.at(-1).y-28:H[0].y+28;ln(sx(e),y1,sx(e),y2,1.4);
                if(!lig)for(let j=0;j<(TRACO[e.d]||0);j++)ln(sx(e),y2+(up?j*7:-j*7),sx(e)+8,y2+(up?j*7+9:-j*7-9),2.2);
              }
              tie[i]=e.para?x:null;
            }
            if(lig)for(let v=1;v<=3;v++)es.forEach((e,j)=>{
              if(TRACO[e.d]<v)return;const yy=yb+(up?1:-1)*(v-1)*6,nx=es[j+1],pv=es[j-1];
              if(nx&&TRACO[nx.d]>=v)ln(sx(e)-.7,yy,sx(nx)+.7,yy,3.6);else if(!(pv&&TRACO[pv.d]>=v))ln(sx(e),yy,sx(e)+(nx?7:-7),yy,3.6);
            });
            if(c.div[b]%3===0&&TRACO[es[0].d]&&[4,8].includes(es[0].d))tx((sx(es[0])+sx(es.at(-1)))/2,lig?yb+(up?-5:14):p.y-(rt?40:8),3,13);
          }
          if(ev.at(-1)&&!ev.at(-1).n)tie[i]=null;
        });
        x0+=mw;
      });
      html+=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">${s}</svg>`;
    });
    sheet.innerHTML=html+'<i class="agulha" hidden></i>';line=sheet.lastChild;
    geo={R};lit=-1;follow(last,false);
  }
  // Desenho de cada acorde no braço: 6 cordas, da mais grave (esquerda) para a mais aguda.
  function desenhos(W){
    const w=84,h=112,D=d.diagramas.slice(0,14),per=Math.max(1,Math.floor((W-10)/w));let s='';
    D.forEach((q,i)=>{
      const x=20+(i%per)*w,y=42+Math.floor(i/per)*h,pr=q.f.filter(v=>v>0),mx=Math.max(...pr,0),b=mx>4?Math.min(...pr):1;
      s+=`<text x="${x+25}" y="${y-18}" font-size="19" text-anchor="middle" fill="${INK}">${q.n}</text>`;
      for(let k=0;k<6;k++)s+=`<path d="M${x+k*10} ${y}v56" stroke="${LINE}"/>`;for(let k=0;k<5;k++)s+=`<path d="M${x} ${y+k*14}h50" stroke="${k||b>1?LINE:INK}" stroke-width="${k||b>1?1:3}"/>`;
      if(b>1)s+=`<text x="${x-5}" y="${y+12}" font-size="13" text-anchor="end" fill="${INK}">${b}</text>`;
      q.f.forEach((v,k)=>{s+=v>0?`<circle cx="${x+k*10}" cy="${y+(v-b)*14+7}" r="4.4" fill="${INK}"/>`:`<text x="${x+k*10}" y="${y-4}" font-size="12" text-anchor="middle" fill="${INK}">${v?'×':'○'}</text>`});
    });
    let H=Math.ceil(D.length/per)*h+8;
    if(d.batida){
      // A batida da mão direita: seta pra baixo e pra cima, como nas cifras.
      const r=d.batida.some((v,i)=>i%2&&v),n=r?16:8,q=Math.min(r?30:44,(W-40)/n);
      s+=`<text x="20" y="${H+16}" font-size="19" fill="${INK}">Batida mais comum</text>`;
      for(let i=0;i<n;i++){
        const x=28+i*q,y=H+30,v=d.batida[r?i:i*2],b=i%2===0,m=r?4:2;
        if(v)s+=`<path d="M${x} ${y}v26" stroke="${INK}" stroke-width="2.4"/><path d="${b?`M${x-6} ${y+19}h12l-6 11z`:`M${x-6} ${y+7}h12l-6 -11z`}" fill="${INK}"/>`;else s+=`<circle cx="${x}" cy="${y+13}" r="2" fill="${LINE}"/>`;
        if(i%m===0)s+=`<text x="${x}" y="${y+50}" font-size="16" text-anchor="middle" fill="${INK}">${i/m+1}</text>`;
        else if(i%m===m/2)s+=`<text x="${x}" y="${y+50}" font-size="15" text-anchor="middle" fill="#4c616d">e</text>`;
      }
      H+=92;
    }
    return{h:H,s:`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">${s}</svg>`};
  }
  function follow(p,roll){
    last=p;if(!line||!d)return;
    let a=0,b=M.length-1;while(a<b){const m=(a+b+1)>>1;M[m].t<=p?a=m:b=m-1}
    const P=M[a].P;let k=0;while(k<P.length-2&&P[k+1][1]<=p)k++;
    const f=Math.min(1,Math.max(0,(p-P[k][1])/(P[k+1][1]-P[k][1]))),o=rows[a],g=geo.R[o.r],x1=o.X(P[k][0]),x2=o.X(P[k+1][0]);
    line.hidden=false;line.style.height=g.end-g.top+24+'px';line.style.transform=`translate(${x1+f*(x2-x1)-1.5}px,${g.y+g.top-12}px)`;
    if(o.r!==lit){if(roll||(lit<0&&p>0)){const c=box.scrollHeight>box.clientHeight+4&&getComputedStyle(box).overflowY!=='visible'?box:document.scrollingElement;const y=sheet.offsetTop+g.y;c.scrollTop=o.r?y-6-(c===box?0:document.querySelector('header')?.offsetHeight||0):0}lit=o.r}
  }
  sheet.onclick=e=>{
    if(!line)return;const r=sheet.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top,n=geo.R.findIndex(g=>y>=g.y&&y<g.y+g.H),o=rows.filter(o=>o.r===n&&o.x0<=x).pop();
    if(!o)return;const P=M[o.n].P;let k=0;while(k<P.length-2&&o.X(P[k+1][0])<=x+3)k++;
    const x1=o.X(P[k][0]),x2=o.X(P[k+1][0]),f=Math.min(.98,Math.max(0,(x-x1)/(x2-x1)));onSeek?.(P[k][1]+(Math.abs(x-x1)<9?0:f)*(P[k+1][1]-P[k][1]));
  };
  let w=0;new ResizeObserver(()=>{if(sheet.clientWidth&&sheet.clientWidth!==w){w=sheet.clientWidth;draw()}}).observe(sheet);
  return{set(x){d=x;line=null;w=sheet.clientWidth;sheet.replaceChildren();head.textContent='';if(d){relogio();draw()}},say(t){head.textContent=t},follow};
}
async function baixar(botao,url,texto){
  const antes=botao.textContent;botao.disabled=true;botao.textContent=texto;
  try{
    const r=await fetch(url);if(!r.ok)throw Error((await r.json().catch(()=>({}))).detail||'erro '+r.status);
    const a=document.createElement('a');a.href=URL.createObjectURL(await r.blob());a.download=decodeURIComponent((r.headers.get('content-disposition')||'').split("''")[1]||'tablatura');a.click();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
  }finally{botao.disabled=false;botao.textContent=antes}
}
