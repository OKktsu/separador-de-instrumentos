# uso: python medir_baixo.py musicas/<id da musica>
# Sem gabarito: compara a energia grave (40-250 Hz) do canal de baixo com a da musica original, em janelas de 0,25 s
import sys,subprocess,numpy as np,soundfile as sf,imageio_ffmpeg
from pathlib import Path
R=44100
def dec(p):
    b=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-i',str(p),'-ac','1','-ar',str(R),'-f','f32le','-'],capture_output=True).stdout
    return np.frombuffer(b,np.float32)
def band(x,lo=40,hi=250,w=R//4):
    n=len(x)//w; X=np.abs(np.fft.rfft(x[:n*w].reshape(n,w)*np.hanning(w),axis=1))**2
    f=np.fft.rfftfreq(w,1/R); return 10*np.log10(X[:,(f>=lo)&(f<hi)].sum(1)+1e-9)
d=Path(sys.argv[1]); o=next(d.glob('original.*'))
print('arquivo',o.suffix,subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-i',str(o)],capture_output=True,text=True,encoding='utf-8',errors='replace').stderr.split('Audio:')[-1].split('\n')[0])
m=band(dec(o)); S={k:band(dec(d/f'{k}.flac')) for k in ['bass','drums','other','guitar','piano','vocals']}
n=min(map(len,[m,*S.values()])); m=m[:n]; b=S['bass'][:n]
act=m>np.median(m)-12
gap=act&(b<m-15)
print('janelas com grave na musica',act.sum(),'| baixo >15 dB abaixo:',gap.sum(),'= %.1f%%'%(100*gap.sum()/act.sum()))
E_={k:v[:n] for k,v in S.items()}
i=0
while i<n:
    if gap[i]:
        j=i
        while j<n and gap[j]: j+=1
        if j-i>=2:
            who=max(E_,key=lambda k:E_[k][i:j].mean())
            print('%d:%04.1f-%d:%04.1f'%(i*.25//60,i*.25%60,j*.25//60,j*.25%60),'musica %.0f baixo %.0f dB; grave foi pra: %s'%(m[i:j].mean(),b[i:j].mean(),who))
        i=j
    else:i+=1
