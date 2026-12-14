"""Bake the RRM standby backdrop once. No animation or runtime GPU dependency."""
from pathlib import Path
import subprocess
import numpy as np

root = Path(__file__).resolve().parents[1]
rng = np.random.default_rng(2026)
rnd, ri = rng.random, rng.integers
w, h, sea = 1920, 1080, 705
y, x = np.indices((h, w), dtype=np.float32)


def noise(nx, ny):
    sx, sy = x * nx / w, y * ny / h
    i, j = sx.astype(int), sy.astype(int)
    a, b = sx - i, sy - j
    grid = rng.normal(size=(ny+1, nx+1))
    return ((1-a)*grid[j,i] + a*grid[j,i+1])*(1-b) + ((1-a)*grid[j+1,i]+a*grid[j+1,i+1])*b


sky = np.array([[6, 11, 33], [10, 32, 68], [18, 60, 109], [66, 94, 151], [243, 134, 101]])
im = np.stack([np.interp(y, [0, 212, 420, 558, 670], c) for c in sky.T], axis=2)
cloud = sum(noise(5*2**i, 14*2**i)*.61**i for i in range(7))
im += cloud[..., None] * (y[..., None]/80+2)
im += np.exp(-((x-1360)/570)**2-((y-587)/160)**2)[...,None]*[87, 30, 12]
gold, ice, red = np.array([255, 164, 64]), np.array([92, 192, 255]), np.array([255, 27, 8])


def light(a,b,color,r=8,scale=1):
    a,b,r=int(a),int(b),int(r)
    region = np.s_[max(0,b-r):b+r+1, max(0,a-r):a+r+1]
    d = ((x[region]-a)**2+(y[region]-b)**2) / r**2
    im[region] += np.maximum(0,(1/(1+60*d)-.016))[...,None]*color*scale


for i in range(340):
    light(ri(w),ri(410),ice,ri(1,5),rnd()*.8)
for layer in range(4):
    a = 0
    while a<w:
        bw = int(ri(11,38)+layer*7)
        b = int(665 - ri(9,112) - rnd()*285*(np.cos(a/235)**6) + layer*15)
        col = np.array([8,15,28]) + (3-layer)*np.array([9,11,17])+rnd()*9
        im[b:sea,a:a+bw] = col
        im[b:sea,a:a+bw//4] *= 1.33
        if rnd()<.5:
            im[b-10:b,a+3:a+bw-4]=col
            im[b-35:b,a+7:a+9]=col
            light(a+7,b-35,red,ri(4,14),1.6)
        c = gold if rnd()<.45 else ice
        if rnd()<.27:
            im[b:b+3,a:a+bw]=c*.9
            im[b:sea,a:a+2]=c*.7
        for line in range(b+5,sea,6+layer):
            if rnd()<.25: continue
            for window in range(a+3,a+bw-4,5+layer):
                if rnd()<.57:
                    im[line:line+ri(2,5),window:window+ri(2,6)] = (c if rnd()<.8 else gold)*rnd()**2 + col
        a += bw+ri(0,5)
for i in range(900):
    light(ri(w),ri(sea-36,sea),gold if rnd()<.65 else ice,ri(4,20),rnd()*2)
# Suspension bridge, two illuminated pylons and a string of road lights.
for tower, high in [(335, 160), (1560, 225)]:
    for side in (-1,1):
        for a in range(0,635):
            p=tower+a*side
            if not 0<=p<w: continue
            b=int(high+(505-high)*(1-(1-a/635)**2))
            im[b:b+4,p]=[13,19,32]
            if a%32==0: im[b:553,p:p+2]=[39,44,58]
            if a%8==0: light(p,b,ice,9,1.35)
        for b in range(high-21,sea):
            p=tower+side*int((b-high)*.03+12)
            im[b:b+1,p-9:p+9]=[23,29,44]
            im[b,p-7:p+1]=[202,111,65]
            im[b,p+1:p+3]=[255,221,167]
        light(tower+side*12,high-22,red,27,2)
    for b in [high+13,high+38,high+175,sea-60]:
        im[b:b+9,tower-16:tower+16]=[24,27,38]
    light(tower,high+15,gold,95,.5)
im[548:564,:]=[13,19,28]
im[549:551,:]=[255,137,46]
for i in range(0,w,18):
    light(i,548,gold,17,1.8)
    if i%90==0:
        im[522:548,i:i+2]=[12,15,22]
        light(i,522,gold,25,2)
for i in range(sea,h):
    depth=(i-sea)/380
    jitter=(rng.normal(size=w)*(4+depth*18)+rnd()*12).astype(int)
    sample=sea-1-((i-sea)*.68*(.35+1.4*rnd())+rng.normal(size=w)*16).astype(int)
    im[i]=im[np.clip(sample,0,sea-1),np.clip(np.arange(w)+jitter,0,w-1)]*(1-depth*.55)*(.28+1.5*rnd()**3)
    im[i]+=np.array([2,10,19])
im *= np.clip(1-.32*((x-960)/960)**2-.25*((y-520)/540)**2,.25,1)[...,None]
im += rng.normal(size=(h,w,1))*2
subprocess.run([str(root/"bin/ffmpeg.exe"),"-v","error","-y","-f","rawvideo","-pix_fmt","rgb24",
                "-s","1920x1080","-i","pipe:0","-frames:v","1","-q:v","3",str(root/"karaoke/web/harbor.jpg")],
               input=im.clip(0,255).astype("uint8").tobytes(),check=True)