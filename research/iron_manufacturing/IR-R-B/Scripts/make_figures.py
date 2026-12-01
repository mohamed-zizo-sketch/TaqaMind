"""Draw figures with Pillow from source records; no statistical fit."""
from PIL import Image, ImageDraw, ImageFont
import numpy as np
from alchimia_analysis import load_plant, ROOT, PROXY, COMPONENTS

def title(name, subtitle):
    im=Image.new("RGB",(1360,810),"#ffffff")
    d=ImageDraw.Draw(im)
    d.text((32,20),name,fill="#203950",font=ImageFont.load_default(size=28))
    d.text((32,64),subtitle,fill="#445a70",font=ImageFont.load_default(size=16))
    return im,d

def panel_data():
    items=[]
    for plant in "ABC":
        _, df=load_plant(plant)
        items += [(f"{plant} / {m}",g) for m,g in df.groupby("Transport")] if "Transport" in df else [("A / mode absent",df)]
    return items

def tick(d, xy, val, anchor):
    d.text(xy,f"{val:,.0f}",fill="#445a70",font=ImageFont.load_default(size=11),anchor=anchor)

def main():
    panels=panel_data()
    im,d=title("Reported Weight and recorded component sum","Axes show kg with log10(1 + value) spacing. Scales vary by panel. All source records are plotted.")
    _, b=load_plant("B")
    for i,(name,df) in enumerate(panels+[("B / all modes",b)]):
        ox,oy=40+(i%3)*428,110+(i//3)*331
        xa,xb,ya,yb=ox+58,ox+405,oy+42,oy+276
        d.text((ox,oy),f"{name} (n={len(df):,})",fill="#203950",font=ImageFont.load_default(size=18))
        x=np.log10(df.Weight.clip(lower=0)+1)
        y=np.log10(df[PROXY]+1)
        xmin,xmax,ymax=x.min(),x.max(),y.max()
        for t in np.linspace(0,1,5):
            j=xa+t*(xb-xa); k=yb-t*(yb-ya)
            d.line((j,ya,j,yb),fill="#dbe7ef"); d.line((xa,k,xb,k),fill="#dbe7ef")
            tick(d,(j,yb+7),10**(xmin+t*(xmax-xmin))-1,"mt")
            tick(d,(xa-6,k),10**(ymax*t)-1,"rm")
        xy=list(zip(xa+(x-xmin)/(xmax-xmin)*(xb-xa),yb-y/ymax*(yb-ya)))
        layer=Image.new("RGBA",im.size); draw=ImageDraw.Draw(layer)
        for xx,yy in xy:
            draw.ellipse((xx-1,yy-1,xx+1,yy+1),fill=(36,104,144,62))
        im.paste(layer,(0,0),layer)
    d.text((32,780),"X-axis: reported Weight (kg). Y-axis: recorded Soil + Water + Other (kg).",fill="#203950",font=ImageFont.load_default(size=15))
    im.save(ROOT/"Figures"/"Weight_by_Transport.png")
    im,d=title("Component distributions by transport context","Boxes show the interquartile range and median. Whiskers show P10 to P90. Recorded zeros are included.")
    xmax=max(float(g[PROXY].quantile(.9)) for _,g in panels)
    scale=lambda v:300+950*np.log10(v+1)/np.log10(xmax+1)
    for v in [0,1,10,100,1000,10000,100000]:
        if v<=xmax:
            x=scale(v); d.line((x,115,x,734),fill="#dbe7ef"); tick(d,(x,750),v,"mt")
    for i,(name,df) in enumerate(panels):
        d.text((30,120+i*120),f"{name} (n={len(df):,})",fill="#203950",font=ImageFont.load_default(size=14))
        for j,(f,c) in enumerate(zip(COMPONENTS+[PROXY],["#24698a","#536e84","#a65438","#203950"])):
            a,q1,m,q3,z=map(scale,df[f].quantile([.1,.25,.5,.75,.9]))
            y=146+i*120+j*19
            d.text((185,y),f if f!=PROXY else "Component sum",fill="#203950",anchor="lm",font=ImageFont.load_default(size=13))
            d.line((a,y,z,y),fill=c,width=2); d.rectangle((q1,y-5,max(q3,q1+1),y+5),outline=c,width=2)
            d.line((m,y-7,m,y+7),fill=c,width=2)
    d.text((300,777),"Recorded values (kg), logarithmic spacing",fill="#203950",font=ImageFont.load_default(size=15))
    im.save(ROOT/"Figures"/"Components_Boxplots.png")

if __name__=="__main__":
    main()
