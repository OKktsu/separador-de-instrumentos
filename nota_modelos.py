# Nota com gabarito: compara o baixo separado com o baixo original gravado (trechos de teste do MUSDB18).
# uso: python nota_modelos.py <pasta que contem musdb/> <combinado, roformer ou demucs>
import sys,subprocess,json,time; sys.path.insert(0,str(__import__('pathlib').Path(__file__).parent))
from pathlib import Path
import numpy as np,imageio_ffmpeg
from separador import separar
W=Path(sys.argv[1]);nome=sys.argv[2];ov=int(sys.argv[3]) if len(sys.argv)>3 else None
FF=imageio_ffmpeg.get_ffmpeg_exe();R=44100
def st(p,i): return np.frombuffer(subprocess.run([FF,'-v','error','-i',str(p),'-map',f'0:a:{i}','-ac','2','-ar',str(R),'-f','f32le','-'],capture_output=True).stdout,np.float32).reshape(-1,2).T.copy()
# faixas do stem.mp4: 0 mix, 1 drums, 2 bass, 3 other, 4 vocals
db=lambda a,b:10*np.log10((a+1e-9)/(b+1e-9))
def sdr(r,e): return float(db((r**2).sum(),((r-e)**2).sum()))
def banda(x,lo,hi):
    X=np.fft.rfft(x,axis=1);f=np.fft.rfftfreq(x.shape[1],1/R);X[:,(f<lo)|(f>=hi)]=0;return np.fft.irfft(X,x.shape[1],axis=1)
def quedas(r,e,h=R//20):
    n=r.shape[1]//h;a=(r[:,:n*h].reshape(2,n,h)**2).mean((0,2));b=(e[:,:n*h].reshape(2,n,h)**2).mean((0,2))
    on=db(a,a.max())>-20; return int((on&(db(b,a)<-10)).sum()),int(on.sum())
fs=sorted(p for p in (W/'musdb').rglob('*.mp4') if 'test' in str(p.relative_to(W)).lower());t=time.time();L=[]
for p in fs:
    m,bx,dr,vo=st(p,0),st(p,2),st(p,1),st(p,4)
    if (bx**2).mean()<1e-6: continue
    kw={'sobreposicao':ov} if ov else {}
    o=separar(m,modelo=nome,**kw)
    e=o['bass'];q,n=quedas(bx,e)
    L.append(dict(f=p.stem,baixo=sdr(bx,e),grave=sdr(banda(bx,30,250),banda(e,30,250)),definicao=sdr(banda(bx,250,4000),banda(e,250,4000)),q=q,n=n,bateria=sdr(dr,o['drums']),voz=sdr(vo,o['vocals']) if (vo**2).mean()>1e-6 else None))
json.dump(L,open(W/f'nota-{nome}{ov or ""}.json','w'))
md=lambda k:np.median([x[k] for x in L if x[k] is not None])
print(nome,ov or '',len(L),'trechos',f'{time.time()-t:.0f}s','| mediana dB:',' '.join(f'{k} {md(k):.2f}' for k in ['baixo','grave','definicao','bateria','voz']),'| sumicos %.2f%%'%(100*sum(x['q'] for x in L)/sum(x['n'] for x in L)))
