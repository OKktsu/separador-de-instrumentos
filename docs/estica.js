// Toca mais devagar sem mudar o tom.
// O som é copiado do original em pedaços de alguns centésimos de segundo. Pra durar mais, de vez em
// quando a cópia volta um pouquinho, no ponto em que a onda mais se parece com a continuação natural.
// Cada instrumento é tratado sozinho, com a busca feita na própria onda dele.
// Este arquivo roda na página (prepara os blocos) e no processador de áudio (faz o som).
const BLOCO=32768,RED=4;
// h: tamanho do pedaço. d: quanto a cópia pode fugir do tempo certo (em segundos).
const JEITO={drums:{h:.022,d:.010},bass:{h:.036,d:.020},vocals:{h:.028,d:.012},guitar:{h:.030,d:.016},piano:{h:.030,d:.016},other:{h:.030,d:.016}};

// Um bloco de um instrumento: os dois canais e uma versão reduzida pra busca.
function prepara(L,R){
  const n=L.length,m=new Float32Array(n/RED);
  for(let i=0,j=0;i<n;i+=RED,j++){let s=0;for(let a=i;a<i+RED;a++)s+=L[a]+R[a];m[j]=s/(2*RED)}
  return{L,R,m};
}

class Faixa{
  constructor(tipo,sr){
    const j=JEITO[tipo]||JEITO.other;
    this.H=Math.round(j.h*sr/RED)*RED;this.D=Math.round(j.d*sr/RED)*RED;
    this.b=new Map();
    this.oL=new Float32Array(this.H);this.oR=new Float32Array(this.H);
    const X=this.H+16;this.a=[new Float32Array(X),new Float32Array(X)];this.c=[new Float32Array(X),new Float32Array(X)];
    this.tm=new Float32Array(this.H/RED);this.bm=new Float32Array((this.H+2*this.D)/RED+8);
  }
  comeca(off){this.n=this.off=off;this.out=0;this.i=this.H;this.novo=true}
  // Copia um trecho do original (silêncio onde não houver nada).
  le(de,n,L,R){
    let i=0;
    while(i<n){
      const x=de+i,k=Math.floor(x/BLOCO),o=x-k*BLOCO,q=Math.min(n-i,BLOCO-o),b=this.b.get(k);
      if(b){L.set(b.L.subarray(o,o+q),i);R.set(b.R.subarray(o,o+q),i)}else{L.fill(0,i,i+q);R.fill(0,i,i+q)}
      i+=q;
    }
  }
  leM(de,n,M){
    const T=BLOCO/RED;let i=0;
    while(i<n){
      const x=de+i,k=Math.floor(x/T),o=x-k*T,q=Math.min(n-i,T-o),b=this.b.get(k);
      if(b)M.set(b.m.subarray(o,o+q),i);else M.fill(0,i,i+q);
      i+=q;
    }
  }
  // De onde copiar o próximo pedaço. n é onde a cópia natural continuaria; só sai dela se fugiu do tempo.
  escolhe(vel){
    const{D,n}=this,alvo=this.off+this.out*vel;
    return Math.abs(n-alvo)<=D?n:this.busca(Math.floor((alvo-D)/RED),Math.ceil((alvo+D)/RED));
  }
  busca(lo,hi){
    const{H,n,tm}=this,N=H/RED;
    hi=Math.min(hi,lo+this.bm.length-N-1);
    if(hi<=lo)return lo*RED;
    let bm=this.bm;const T=hi-lo+1;
    this.leM(Math.round(n/RED),N,tm);this.leM(lo,T+N,bm);
    let e=1e-9,best=-1e9,s=lo;for(let i=0;i<N;i++)e+=bm[i]*bm[i];
    for(let k=0;k<T;k++){
      let c=0;for(let i=0;i<N;i++)c+=tm[i]*bm[k+i];
      const r=c/Math.sqrt(e);if(r>best){best=r;s=lo+k}
      e+=bm[k+N]*bm[k+N]-bm[k]*bm[k];if(e<1e-9)e=1e-9;
    }
    // Acerto fino, agora amostra por amostra.
    const[a,A]=this.a,[c,C]=this.c;this.le(n,H,a,A);this.le(s*RED-RED,H+2*RED,c,C);
    let m=-1e9,f=0;
    for(let k=0;k<=2*RED;k++){let x=0,y=1e-9;for(let i=0;i<H;i+=2){const p=a[i]+A[i],q=c[i+k]+C[i+k];x+=p*q;y+=q*q}x/=Math.sqrt(y);if(x>m){m=x;f=k}}
    return s*RED-RED+f;
  }
  pedaco(vel){
    const{H,oL,oR}=this,s=this.escolhe(vel),n=this.n;
    this.le(s,H,oL,oR);
    if(s!==n){
      const[a,A]=this.a;this.le(n,H,a,A);
      // Ondas parecidas somam direto; ondas diferentes (pratos) precisam de compensação pra não afundar.
      let pp=1e-9,qq=1e-9,pq=0;for(let i=0;i<H;i++){pp+=a[i]*a[i]+A[i]*A[i];qq+=oL[i]*oL[i]+oR[i]*oR[i];pq+=a[i]*oL[i]+A[i]*oR[i]}
      const r=Math.max(0,Math.min(1,pq/Math.sqrt(pp*qq)));
      for(let i=0;i<H;i++){
        const w=.5-.5*Math.cos(Math.PI*(i+.5)/H),v=1-w,g=1/Math.sqrt(w*w+v*v+2*r*w*v);
        oL[i]=(oL[i]*w+a[i]*v)*g;oR[i]=(oR[i]*w+A[i]*v)*g;
      }
    }
    if(this.novo){this.novo=false;for(let i=0;i<220;i++){oL[i]*=i/220;oR[i]*=i/220}}
    this.n=s+H;this.out+=H;this.i=0;
  }
  toca(L,R,de,vel){
    for(let i=de;i<L.length;){
      if(this.i>=this.H)this.pedaco(vel);
      const q=Math.min(L.length-i,this.H-this.i);
      L.set(this.oL.subarray(this.i,this.i+q),i);R.set(this.oR.subarray(this.i,this.i+q),i);
      i+=q;this.i+=q;
    }
  }
}

if(typeof registerProcessor==='function')registerProcessor('estica',class extends AudioWorkletProcessor{
  constructor(o){
    super();const p=o.processorOptions;Object.assign(this,p);
    this.f=p.tipos.map(t=>new Faixa(t,sampleRate));for(const f of this.f)f.comeca(p.off);
    this.quadro=Math.round(p.t0*sampleRate);this.feito=0;this.vivo=true;
    this.port.onmessage=({data:d})=>{
      if(d.para){this.vivo=false;return}
      d.faixas.forEach((b,i)=>this.f[i].b.set(d.k,b));this.tem=d.k;
    };
  }
  process(_,saidas){
    if(!this.vivo)return false;
    const N=saidas[0][0].length,de=Math.max(0,this.quadro-currentFrame);
    if(de>=N)return true;
    saidas.forEach((s,i)=>this.f[i].toca(s[0],s[1],de,this.vel));
    this.feito+=N-de;
    const p=this.off+this.feito*this.vel;
    if(p>=this.fim){this.port.postMessage({fim:true});this.vivo=false;return false}
    // Pede o próximo bloco com uns 3 segundos de folga e solta os que já passaram.
    const k=Math.floor((p+3*sampleRate)/BLOCO);
    if(k>this.tem&&!(this.pediu>=this.tem+1)){this.pediu=this.tem+1;this.port.postMessage({quero:this.pediu})}
    const v=Math.floor(p/BLOCO)-2;if(v>=0)for(const f of this.f)f.b.delete(v);
    return true;
  }
});
if(typeof module!=='undefined')module.exports={prepara,Faixa,BLOCO,JEITO};
