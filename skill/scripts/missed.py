#!/usr/bin/env python3
"""missed.py: where a LiDAR walk saw surfaces, and which of them no surface of the house model explains.

  face   where the surfaces in a box are, as numbers
         missed.py face WALK.npz... 'x+;X0,X1;Y0,Y1;Z0,Z1'... [--fit | --step FEET]
  align  place one fused cloud in the house frame, by the model or by walls that are known
         missed.py align [MODEL.glb | PLACED.npz [ITS_CAPTURE.zip]] [CAPTURE.zip] CLOUD.ply OUT.npz [--drift] [--floor Z] [--at X0 X1 Y0 Y1] [--face 'x+=12.5']... [--init DEG X Y]
  join   place several walks of one storey beside each other, by the walls and by what their photos show of the same rooms, without a model. For each place it names two photos to compare
         missed.py join OUTDIR CAPTURE.zip CAPTURE2.zip... [--place WALK.npz]... [--same|--not A B DEG X Y Z]... [--spot A PHOTO X Y B PHOTO X Y]...
  faces  each wall, floor and ceiling of the model beside where the walks have it, and whether all of it is off or which part
         missed.py faces house.json [LAYER.glb...] WALK.npz... [--room SLUG]        (reads house.glb beside house.json)
  find   list flat patches of all walks that nothing explains, largest first
         missed.py find MODEL.glb OUT.json WALK.npz... [--items ITEMS.jsonl --drawn DRAWN.glb --floors -1=-9,0=0,1=9]
                        [--off 0.21] [--outside] [--skip REGEX]
  cut    a thin cut through clouds, over the model if there is one, as one picture
         missed.py cut [MODEL.glb] OUT.png 'WALK.npz,WALK2.npz;x|y|z;AT;HALF;A0,A1;B0,B1'... [--color source|photo|height]

House frame: feet, z up. The model is glTF in metres, y up. CLOUD.ply comes from `roomcapture.py fuse`.
--items is one catalog record per line; it gives the rooms and the
records' names. --drawn is a glTF of the house with the records in it, each node named "... (CODE)".
--floors gives the z of each level used in the rooms' geom.level. Needs numpy, scipy, trimesh, shapely, pillow.
"""
import argparse,json,math,os,re,sys
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'capture'))
from types import SimpleNamespace
import numpy as np
F=3.280839895
SOURCES=('photo','mesh')                       # what src in a walk.npz says: 0 the fused depth of photos and recording, 1 the phone's own mesh
MOST=16                                        # surfaces listed of one box: a flight of stairs has fewer treads
FEW=30                                         # fewer points than this are no surface

def stop(why): raise SystemExit(f'missed.py: {why}')

TYPES=dict(float='<f4',float32='<f4',double='<f8',uchar='u1',uint8='u1',ushort='<u2',uint16='<u2',int='<i4',int32='<i4')

def ply(f):
    "points, the way each looks and colours of a cloud of `roomcapture.py fuse`, in feet with z up; what the file lacks is None"
    with open(f,'rb') as h: b=h.read()
    head,_,body=b.partition(b'end_header\n'); part=head[:4096].decode('ascii','replace').split('element ')
    try:
        if not part[0].startswith('ply\nformat binary_little_endian'): raise ValueError
        rows=part[1].splitlines(); t=np.dtype([(w[2],TYPES[w[1]]) for w in map(str.split,rows[1:]) if w and w[0]=='property'])
        if rows[0].split()[0]!='vertex': raise ValueError
        v=np.frombuffer(body,t,int(rows[0].split()[1])); up=lambda *k: np.stack([v[k[0]],-v[k[2]],v[k[1]]],1).astype(float)
        return up('x','y','z')*F,up('nx','ny','nz') if 'nx' in t.names else None,np.stack([v['red'],v['green'],v['blue']],1) if 'red' in t.names else None
    except (ValueError,KeyError,IndexError): stop(f'{f} is no cloud that can be read: make one with roomcapture.py fuse')

def clouds(files):
    "each file's points P, the way each looks N, its source src and colours C (N and C may be None), under the shortest name that tells the files apart"
    parts=[os.path.abspath(f).split(os.sep) for f in files]
    for f,p in zip(files,parts):
        k=next((k for k in range(1,len(p)) if sum(q[-k:]==p[-k:] for q in parts)==1),1); c=SimpleNamespace(name='/'.join(p[-k:]))
        if not os.path.isfile(f): stop(f'there is no file {f}')
        c.held=''
        if f.endswith('.ply'):
            c.P,c.N,c.C=ply(f); c.src=np.zeros(len(c.P),'u1')
            print(f"{c.name}: not placed in the house. Feet, z up: x is the file's x, y is minus its z, z is its y (the file is in metres, y up). 0 is where the phone began, not the floor, and walls need not run along x or y. It spans {spans(c.P)}")
        else:
            import share; share.check(f)
            try: z=np.load(f); c.P,c.N,c.src=z['P'],z['N'],z['src']; c.C=z['C'] if 'C' in z else None; c.held=str(z['held']) if 'held' in z else 'xyz'
            except (OSError,ValueError,KeyError,IndexError,EOFError): stop(f'{f} is no placed walk: make one with missed.py align')
        yield c

def spans(p): return extent(p,range(3)) if len(p) else 'nothing'

def box_of(text):
    "'x+;0,10;-5,5;1,7' as axis, sign and a low and a high end for x, y and z"
    m=re.fullmatch(r'([xyz])([+-])((?:;[^;,]+,[^;,]+){3})',text.replace(' ',''))
    try: b=np.array([[float(v) for v in r.split(',')] for r in m[3][1:].split(';')]); good=np.isfinite(b).all() and (b[:,0]<b[:,1]).all()
    except (TypeError,ValueError): good=False
    if not good: stop(f"cannot read the box '{text}': write 'x+;X0,X1;Y0,Y1;Z0,Z1' in feet, the smaller number first. x+ is a surface that looks toward larger x, z- a ceiling")
    return 'xyz'.index(m[1]),1 if m[2]=='+' else -1,b

def peaks(v,lo,hi):
    """the surfaces in positions v along one axis: [(middle, points, spread, at the edge, which of v)], and how many small ones are left out"""
    n=max(3,int(np.ceil((hi-lo)/.02))); B=(hi-lo)/n; h=np.histogram(v,n,(lo,hi))[0]; h=np.convolve(h,[1,2,3,2,1],'same')/9; top=[]
    up=np.flatnonzero((h>0)&(h>=np.r_[0,h[:-1]])&(h>=np.r_[h[1:],0]))
    for i in up[np.argsort(-h[up],kind='stable')]:
        if all(abs(i-j)*B>=.08 and h[min(i,j):max(i,j)+1].min()<.6*h[i] for j in top): top.append(int(i))
    top.sort(); cuts=[lo]+[lo+(a+h[a:b+1].argmin()+.5)*B for a,b in zip(top,top[1:])]+[hi]; out=[]
    for i,a,b in zip(top,cuts,cuts[1:]):
        k=np.flatnonzero((v>=a)&(v<=b)&(abs(v-lo-(i+.5)*B)<.15))
        if len(k)<FEW: continue
        p16,m,p84=np.percentile(v[k],[16,50,84]); out.append((m,len(k),(p84-p16)/2,min(i,n-1-i)*B<.05,k))
    size=sorted((p[1] for p in out),reverse=True); keep=[p for p in out if p[1]>=max(size[0]/100,size[MOST-1] if len(size)>=MOST else 0)]
    return keep,len(out)-len(keep)

def plane(p,n,a):
    "the largest flat piece among points p that look along n, as heights along axis a over the other two: (slopes, middle, normal, residual, points on it)"
    o=[i for i in range(3) if i!=a]; rng=np.random.default_rng(0); few=p[rng.choice(len(p),min(len(p),20000),False)]
    i=max(rng.integers(0,len(p),150),key=lambda i:(abs((few-p[i])@n[i])<.06).sum()); k=abs((p-p[i])@n[i])<.08
    for _ in range(8):
        if k.sum()<FEW: return None
        c=p[k].mean(0); w=np.linalg.svd(np.cov((p[k]-c).T))[0][:,2]; w=w*np.sign(w@n[k].mean(0)); k=abs((p-c)@w)<.06
    return (-w[o]/w[a],c,w,float(np.sqrt(np.mean(((p[k]-c)@w)**2))),k) if k.sum()>=FEW and abs(w[a])>.1 else None

def extent(q,o):
    lo,hi=np.percentile(q,[2,98],axis=0); return '  '.join(f"{'xyz'[i]} {lo[i]:.1f}..{hi[i]:.1f}" for i in o)

def face(opt):
    walks=[a for a in opt.what if ';' not in a]; boxes=[box_of(a) for a in opt.what if ';' in a]; plain=not opt.fit and opt.step is None
    if not walks or not boxes: stop("name a walk and a box: missed.py face walk.npz 'x+;X0,X1;Y0,Y1;Z0,Z1'")
    if opt.step is not None and not opt.step>0: stop('--step is a length in feet, such as 0.5')
    W=list(clouds(walks)); wide=max(len(w.name) for w in W)
    for w in W:
        if w.N is None: stop(f'{w.name} does not say which way its points look: make the cloud with roomcapture.py fuse')
    print("Feet, in the frame of the walk file. photo: fused depth of photos and recording. mesh: the phone's own mesh."+(' Spread in inches: two thirds of the points lie within it.' if plain else ''))
    for a,sign,b in boxes:
        A='xyz'[a]; o=[i for i in range(3) if i!=a]
        print(f"\n{A}{'+-'[sign<0]}  in "+', '.join(f"{'xyz'[i]} {b[i,0]:g}..{b[i,1]:g}" for i in range(3)))
        if plain: print(f"  {'walk':{wide}}  source {A:>8}   points  spread  seen over")
        for w in W:
            name,P,N,src=w.name,w.P,w.N,w.src
            # a slope or a lawn turns away from its axis; a peak wants only what looks along it
            inside=((P>=b[:,0])&(P<=b[:,1])).all(1)&(N[:,a]*sign>(.85 if plain else .5))
            for s,source in enumerate(SOURCES):
                k=np.flatnonzero(inside&(src==s)); p=P[k].astype(float); head=f'  {name:{wide}}  {source:6}'
                if len(k)<FEW: print(f'{head} too few points ({len(k)})')
                elif opt.fit: fitted(head,p,N[k].astype(float),a,sign,o)
                elif opt.step: table(head,p,a,o,b,opt.step)
                else:
                    found,small=peaks(p[:,a],*b[a])
                    if not found: print(f'{head} no surface, only scattered points ({len(k)})')
                    for m,n,spread,edge,q in found: print(f'{head} {m:8.2f} {n:8}  {12*spread:6.1f}  {extent(p[q],o)}'+('   at the edge of the box: make the box wider' if edge else ''))
                    if small: print(f'{head} and {small} smaller')

def fitted(head,p,n,a,sign,o):
    f=plane(p,n,a); A='xyz'[a]
    if f is None: return print(f'{head} nothing flat ({len(p)} points)')
    slope,c,w,rms,k=f; off=np.degrees(np.arccos(min(1,w[a]*sign)))
    print(f"{head} {A} = {c[a]:.2f} at "+', '.join(f"{'xyz'[i]} {c[i]:.2f}" for i in o)+'; '+', '.join(f"{12*s:+.2f} in per ft of {'xyz'[i]}" for s,i in zip(slope,o)))
    print(f"{'':{len(head)}} tilt {off:.1f} degrees from {A}{'+-'[sign<0]}, looks to ({', '.join(f'{v:.3f}' for v in w)}); residual {12*rms:.2f} in; {k.sum()} of {len(p)} points; {extent(p[k],o)}")

def table(head,p,a,o,b,step):
    n=[int(np.ceil((b[i,1]-b[i,0])/step-1e-6)) for i in o]
    if n[0]>40 or n[1]>200: stop(f'the table would be {n[0]} columns wide and {n[1]} rows high: take a larger --step or a smaller box')
    i,j=(np.minimum(((p[:,i]-b[i,0])/step).astype(int),m-1) for i,m in zip(o,n)); mid=lambda i,k: b[i,0]+(k+.5)*step
    print(f"{head} {'xyz'[a]}, the median of each {step:g} ft; rows {'xyz'[o[1]]}, columns {'xyz'[o[0]]}, both by the middle of the cell; blank: fewer than 5 points")
    print(' '*9+''.join(f'{mid(o[0],x):8.2f}' for x in range(n[0])))
    for y in reversed(range(n[1])):
        q=[p[(i==x)&(j==y),a] for x in range(n[0])]; print((f'{mid(o[1],y):9.2f}'+''.join(f'{np.median(v):8.2f}' if len(v)>=5 else ' '*8 for v in q)).rstrip())

def geoms(f):
    import trimesh
    if not os.path.isfile(f): stop(f'there is no file {f}')
    try: sc=trimesh.load(f,force='scene')
    except Exception as e: stop(f'{f} is no model that can be read ({type(e).__name__}): give the .glb of the house')
    for n in sc.graph.nodes_geometry:
        T,g=sc.graph[n]; m=sc.geometry[g]
        if not hasattr(m,'faces'): continue
        V=trimesh.transform_points(m.vertices,T)*F; yield n,trimesh.Trimesh(np.c_[V[:,0],-V[:,2],V[:,1]],m.faces,process=False)

def rot(p,d): return np.c_[p[:,0]*np.cos(d)-p[:,1]*np.sin(d),p[:,0]*np.sin(d)+p[:,1]*np.cos(d),p[:,2]]

def known_of(text):
    "'x+=12.5' as axis, sign and place"
    m=re.fullmatch(r'([xyz])([+-])=(-?[\d.]+)',text.replace(' ',''))
    try: return 'xyz'.index(m[1]),1 if m[2]=='+' else -1,float(m[3])
    except (TypeError,ValueError): stop(f"cannot read the face '{text}': write 'x+=12.5' for a surface that looks toward larger x and is at x 12.5 ft")

def walk_of(capture,cloud):
    "cloud and phone mesh of a capture in feet, z up, 0 where the phone began: points, the way each looks, colours, source, height of the floor, the capture's id and world"
    P,N,C=ply(cloud); src=np.zeros(len(P),'u1'); fl=None; of={}
    if N is None or len(P)<1000: stop(f'{cloud} '+('does not say which way its points look' if N is None else f'has only {len(P)} points')+': make the cloud with roomcapture.py fuse')
    if capture:
        from scipy.spatial import cKDTree
        import roomcapture as rc, depthview
        if not os.path.exists(capture): stop(f'there is no capture {capture}')
        try: s=rc.Session(capture)
        except (OSError,ValueError,KeyError,__import__('zipfile').BadZipFile): stop(f'{capture} is no capture: give the zip of the walk, or leave it out')
        w=s.main_world(); fl=s.floor(w); fl=None if fl is None else fl*F; of=dict(capture=str(s.info['id']),world=str(w),others=[x.id for x in s.stills.values() if x.world!=w],session=s)
        # the phone's own mesh comes from continuous depth, so it also covers what no photo shows
        v,f,_=s.mesh().get(w,(np.zeros((0,3)),np.zeros((0,3),int),0)); up=lambda v:np.stack([v[:,0],-v[:,2],v[:,1]],1)
        MP,MN=depthview.strewn(v,f,.004/F**2)
        MP,MN=up(MP)*F,up(MN)
        # do the mesh's faces look toward the camera, as the cloud's do?
        d,i=cKDTree(P).query(MP[::50],distance_upper_bound=.15); j=np.isfinite(d)
        if j.any() and np.median(np.einsum('ij,ij->i',MN[::50][j],N[i[j]]))<0: MN=-MN
        src=np.r_[src,np.ones(len(MP),'u1')]; P=np.r_[P,MP]; N=np.r_[N,MN]; C=None if C is None else np.r_[C,np.full((len(MP),3),150,'u1')]
    return P,N,C,src,lowest(P,N) if fl is None else fl,of

def lowest(P,N):
    "the height of the lowest large level surface, or None"
    z=P[N[:,2]>.95,2]; found=peaks(z,z.min()-.1,z.max()+.1)[0] if len(z) else []
    return min((p[0] for p in found if p[1]>.2*max(q[1] for q in found)),default=None)

def by_itself(session,of,P,N,C,src,fl):
    "a walk that slid, laid on what it saw itself at other times, before it has any place: its cloud again, its floor, and how the phone drifted as Place takes it, or None where it is left as it was"
    import alone,drift,fusion,place as places
    pl=places.Place(0,[0,0,0],world=of['world']); maps=drift.looks(session,of['world'],pl)
    if len(maps)<3: stop('the capture has too little sure depth to follow a drift through it')
    moves,T,each,now,strong,before,after,why=alone.find(maps); words=lambda v: ', '.join(f'{100*s:.0f}% of the {n}' for s,n in zip(v,('walls','floors and ceilings')) if s==s) or 'nothing'
    print(f'\ndrift, from {len(maps)} depth maps: of what was seen again {alone.APART:.0f} seconds later or more, {words(before)} lie where they lay'+('' if why else f', and {words(after)} with the moves'))
    if why: print(why+'. The walk is left as it was'); return P,N,C,src,fl,None
    drift.say(moves,T,each,now,strong,[(x.id,x.t) for x in session.stills.values() if x.world==of['world']],alone=True)
    if after[0]<alone.ENOUGH and (bad:=[t for t,s in zip(T,now) if s<.6]): print('STILL DOUBLE about second '+', '.join(f'{t:.0f}' for t in bad)+': take no size from there')
    pl.drift=moves; session.bend(pl); c=fusion.kept(session,of['world'],colours=C is not None); P,N=pl.points(c['p']),pl.ways(c['n'])
    print(f"The walk is put right by these moves, up to {np.linalg.norm(moves[:,1:4],axis=1).max():.1f} ft, without the phone's own mesh, which cannot be. x and y here are the phone's, not yet those of the place below.\nIT AGREES WITH ITSELF, WHICH IS NO PROOF THAT IT IS RIGHT: a slide that nothing seen again contradicts is still in it. Check a long distance with a laser, and lay the walk on the model once there is one.\n"
          "THE MOVES CAN ALSO BEND A WALK THAT WAS RIGHT, and 2 to 3 ft can be left at the worst place even where 80% agrees: with drift added on purpose, 28 of 90 walks kept over 0.5 ft somewhere, and 10 over 1 ft. Look first at the moves marked not held. Two surfaces less than a foot apart, one seen only early and one only late, may have been drawn together.")
    return P,N,c.get('c'),np.zeros(len(P),'u1'),lowest(P,N),moves

def heading(N):
    "the turn of the walls from the axes in degrees, 0 to 90"
    g=abs(N[:,2])<.15; a=np.degrees(np.arctan2(N[g,1],N[g,0]))%90; h,_=np.histogram(a,900,(0,90)); h=np.convolve(np.r_[h[-10:],h,h[:10]],np.hanning(15),'same')[10:-10]; return h.argmax()*.1+.05

def square(P,N):
    "heading, made exact: the turn at which the walls, seen from above, are the thinnest lines"
    g=np.flatnonzero(abs(N[:,2])<.15); g=g[::max(1,len(g)//60000)]; H=heading(N); far=np.linalg.norm(P[g,:2],axis=1).max()+.1
    def thin(d):
        p,n=rot(P[g],np.radians(-d)),rot(N[g],np.radians(-d)); return sum((np.histogram(p[n[:,a]*sg>.95,a],int(2*far/.03),(-far,far))[0].astype(float)**2).sum() for a in (0,1) for sg in (1,-1))
    for reach,step in ((5,.25),(.3,.05)): H=max(H+np.arange(-reach,reach+step/2,step),key=thin)
    return H%90

def tops(S,n,apart):
    "the n highest places of an array, none nearer to a higher one than `apart` cells"
    S=S.copy(); out=[]
    while len(out)<n and S.max()>0:
        i=np.unravel_index(S.argmax(),S.shape); out.append((float(S[i]),i)); S[tuple(slice(max(0,j-apart),j+apart+1) for j in i)]=0
    return out

def firsts(cells):
    "the index of the first of each different row of whole numbers, by the order of the rows; quicker than np.unique(axis=0)"
    c=np.asarray(cells).astype(np.int64); low=c.min(0); room=[int(v) for v in c.max(0)-low+1]
    if math.prod(room)>=1<<62: return np.unique(c,axis=0,return_index=True)[1]
    k=np.zeros(len(c),np.int64)
    for i,n in enumerate(room): k=k*n+(c[:,i]-low[i])
    return np.unique(k,return_index=True)[1]

def surfaces(known,floor=None):
    "points on a model, or of a walk that is placed, and the way each looks; with a floor, only what is near it"
    if known.endswith('.npz'):
        w=next(clouds([known]))
        if not {'x','y'}<=set(w.held): stop(f'{known} has no place in the house itself: align it first')
        k=firsts(np.floor(w.P/.12)); V,VN=w.P[k].astype(float),w.N[k].astype(float)
        if floor is not None: k=(V[:,2]>floor-1.5)&(V[:,2]<floor+9.5); V,VN=V[k],VN[k]
        if not len(V): stop(f'{known} has nothing near a floor at z {floor:g}: --floor is the height in the house of the floor walked on')
        return V,VN
    import trimesh
    VS,NS=[],[]
    for n,m in geoms(known):
        if re.match(r'(roof|site|structure|foundation|gable|chim)',n) and floor is not None: continue
        z=m.vertices[:,2]
        if floor is not None and (z.min()>floor+9.5 or z.max()<floor-1.5): continue
        p,fi=trimesh.sample.sample_surface(m,max(50,int(m.area*12)),seed=1); VS.append(p); NS.append(m.face_normals[fi])
    if not VS: stop(f'the model has nothing near a floor at z {floor:g}: --floor is the height in the house of the floor walked on')
    return np.concatenate(VS),np.concatenate(NS)

def by_model(opt,model,P,N,fl):
    "placements in the model, the best first: (goodness, turn, x, y, z, what was matched)"
    from scipy.signal import fftconvolve
    from scipy.spatial import cKDTree
    V,VN=surfaces(model,opt.floor)
    H=heading(N); z0=opt.floor-fl; px=.15; best=[]; box=opt.at
    mw=abs(VN[:,2])<.2; lo=V[:,:2].min(0)-3; sz=((V[:,:2].max(0)+3-lo)/px).astype(int)+1
    DIR=[np.array(x,float) for x in ((1,0),(-1,0),(0,1),(0,-1))]
    def im(p,n,d,lo,sz,bl):
        k=n[:,:2]@d>.95; I=np.zeros(sz); ij=((p[k,:2]-lo)/px).astype(int); np.add.at(I,(ij[:,0],ij[:,1]),1); I=np.minimum(I,np.percentile(I[I>0],80) if (I>0).any() else 1)
        if bl:
            G=np.exp(-.5*((np.arange(-4,5))/1.5)**2); I=fftconvolve(fftconvolve(I,G[:,None],'same'),G[None],'same')
        return I/max(I.max(),1e-9)
    if opt.init: best=[(0,np.radians(opt.init[0]),opt.init[1],opt.init[2])]
    else:
        MI=[im(V[mw],VN[mw],d,lo,sz,True) for d in DIR]
        sub=np.flatnonzero((abs(N[:,2])<.15)&((P[:,2]-fl)>.5)); sub=sub[::max(1,len(sub)//300000)]
        if len(sub)<FEW: stop('the cloud shows no walls to place it by: give --init')
        for q in range(4):
            th=np.radians(-H+90*q); p,n=rot(P[sub],th),rot(N[sub],th); l2=p[:,:2].min(0)-1; s2=((p[:,:2].max(0)+1-l2)/px).astype(int)+1
            S=sum(fftconvolve(M,im(p,n,d,l2,s2,False)[::-1,::-1],'full') for M,d in zip(MI,DIR))
            mid=np.median(p[:,:2],0); ix=np.arange(S.shape[0]); iy=np.arange(S.shape[1])
            sx=lo[0]+(ix-(s2[0]-1))*px-l2[0]; sy=lo[1]+(iy-(s2[1]-1))*px-l2[1]
            S=np.where(((mid[0]+sx>box[0])&(mid[0]+sx<box[1]))[:,None]&((mid[1]+sy>box[2])&(mid[1]+sy<box[3]))[None],S,0)
            best+=[(v,th,sx[i],sy[j]) for v,(i,j) in tops(S,2,10)]
        best.sort(reverse=True)
        if not best: stop('no wall of the model fits with the middle of the walk in --at: make the box larger')
        best=[b for i,b in enumerate(best) if i<2 or b[0]>.7*best[0][0]][:5]
    tree=cKDTree(np.c_[V,VN]); vox=firsts(np.floor(P/.12))
    def icp(th,tx,ty,tz,rs=(1.,.7,.5,.35,.25,.25,.2,.2,.2,.2)):
        for r in rs:
            p=rot(P[vox],th)+[tx,ty,tz]; n=rot(N[vox],th)
            d,i=tree.query(np.c_[p,n],distance_upper_bound=r*1.3,workers=-1); k=np.isfinite(d); i=i[k]; p,n=p[k],n[k]; vn=VN[i]
            k=(np.einsum('ij,ij->i',n,vn)>.93); p,vn,i=p[k],vn[k],i[k]; e=np.einsum('ij,ij->i',V[i]-p,vn); k=abs(e)<r; p,vn,e=p[k],vn[k],e[k]
            if len(e)<FEW: return None
            wt=1/(1+(e/(r/3))**2); J=np.c_[(p[:,0]*vn[:,1]-p[:,1]*vn[:,0]),vn]
            x=np.linalg.solve((J*wt[:,None]).T@J+np.eye(4)*1e-6,J.T@(wt*e)); t=x[0]; q=rot(np.array([[tx,ty,0.]]),t)[0]; th+=t; tx,ty,tz=q[0]+x[1],q[1]+x[2],tz+x[3]
        rms,cov=float(np.sqrt(np.average(e**2,weights=wt))),len(e)/len(vox)
        return cov/(.05+rms),th,tx,ty,tz,(rms,cov,(abs(vn)>.9).sum(0)/len(vox))
    R=[r for r in (icp(*b[1:],z0) for b in best) if r]
    if not R: stop('nothing of the cloud lies near the model there: look at --floor, --at and --init')
    return sorted(R,key=lambda r:-r[0])

def by_faces(opt,known,P,N,fl):
    "placements by known faces alone, the best first, as by_model gives them. An axis without a known face keeps 0 where the phone began"
    g=np.flatnonzero(abs(N[:,2])<.15); g=g[::max(1,len(g)//300000)]; B=.02; out=[]; z=opt.floor-fl; p0,n0=P[g],N[g]
    if len(g)<FEW: stop('the cloud shows no walls to place it by: a photo of the walls beside it is needed')
    H=square(P,N)
    K=1-(np.arange(-6,7)*B/.14)**2; side=[k for k in known if k[0]<2]
    if opt.init: turns=[np.radians(opt.init[0])]
    elif side: turns=[np.radians(-H+90*q) for q in range(4)]
    else: turns=[np.radians(-H if H<=45 else 90-H)]
    for th in turns:
        p,n=rot(p0,th),rot(n0,th); shifts=[]
        for a in (0,1):
            F_=[(sg,v) for b,sg,v in side if b==a]
            if opt.init: shifts.append([(0,opt.init[1+a])]); continue
            if not F_: shifts.append([(0,0.)]); continue
            lo,hi=p[:,a].min()-1,p[:,a].max()+1; m=int((hi-lo)/B)+1; T=np.arange(min(v for _,v in F_)-hi,max(v for _,v in F_)-lo,B); S=np.zeros(len(T))
            for sg,v in F_: S+=np.sqrt(np.maximum(0,np.interp(v-T,lo+(np.arange(m)+.5)*B,np.convolve(np.histogram(p[n[:,a]*sg>.95,a],m,(lo,lo+m*B))[0],K,'same'),0,0))/len(p))
            if opt.at: mid=np.median(p[:,a]); S[(mid+T<opt.at[2*a])|(mid+T>opt.at[2*a+1])]=0
            shifts.append([(v,T[i]) for v,(i,) in tops(S,4,6)])
        out+=[(a+b,th,x,y,z,None) for a,x in shifts[0] for b,y in shifts[1]]
    if not out: stop('no surface of the cloud can be one of the known faces: look at --face, --at and which side each face looks to')
    return sorted(out,key=lambda r:-r[0])[:12]

def onto(known,P,N,th,t,steps):
    "moves a placement onto the known faces, each face counting the same"
    p,n=rot(P,th),rot(N,th); t=np.array(t,float)
    for near in steps:
        for a in range(3):
            e=[d[abs(d)<near] for d in (v-t[a]-p[n[:,a]*sg>.9,a] for b,sg,v in known if b==a)]; e=[np.median(d) for d in e if len(d)>=FEW]
            if e: t[a]+=np.mean(e)
    return t

def capture_id(npz):
    "which capture a placed walk is of"
    try:
        with np.load(npz) as z: return str(z['capture'])
    except (OSError,KeyError,ValueError): return None

def capture_of(f):
    import roomcapture as rc
    try: return str(rc.Session(f).info['id'])
    except (OSError,ValueError,KeyError,__import__('zipfile').BadZipFile): stop(f'{f} is no capture: give the zip of the walk, or leave it out')

def seen_by(placed,its,session,world,R):
    "what a placed walk and this one say of each place that was found: [(words, None or what is against it)]. its: the capture of the placed one, whose cameras then speak too"
    import roomcapture as rc, together, place as places
    w=next(clouds([placed]))
    if its:
        s=rc.Session(its); at=places.load(placed,s,s.main_world())
        a=together.alone(together.walk(s,placed),at)
    else: a=together.alone(together.cloud(placed,w.P,w.N))
    b=together.alone(together.walk(session,'this walk'))
    return [together.said(together.Fit(a,b,r[1],np.array(r[2:5],float),max(1,len(b.p)//20000))) for r in R]

def join(opt):
    import roomcapture as rc, fusion, measure, place as places, together
    names=[os.path.splitext(os.path.basename(f.rstrip('/')))[0] for f in opt.captures]
    if len(set(names))<len(names): stop('two of the captures have one name, and each gives a file of its name: rename one')
    if len(names)<2: stop('join takes two captures at least. For one walk there is align')
    if not opt.limit>0: stop('--limit is a number of minutes')
    S={}; watch=together.Watch(opt.limit)
    for n,f in zip(names,opt.captures):
        if not os.path.exists(f): stop(f'there is no capture {f}')
        try: S[n]=rc.Session(f)
        except (OSError,ValueError,KeyError,__import__('zipfile').BadZipFile): stop(f'{f} is no capture: give the zip of the walk')
    placed,slid={},{}
    for f in opt.place or []:
        n=next((n for n in names if str(S[n].info['id'])==capture_id(f)),None)
        if n is None: stop(f'{f} is of none of these captures: give the walk.npz that align wrote, and its capture too')
        if n in placed or n in slid: stop(f'{f}: another place was given for {n} already')
        p=places.load(f,S[n],S[n].main_world())
        if {'x','y'}<=set(p.held): placed[n]=p
        else: slid[n]=p; print(f"{f} has no place in the house itself: {n} is placed by what it saw"+('' if p.drift is None else f', put right by the moves in the file, up to {np.linalg.norm(p.drift[:,1:4],axis=1).max():.1f} ft'))
    walks=[]
    for n,s in S.items():
        try: watch(f'reads {n}, walk {len(walks)+1} of {len(S)}')
        except together.Late: stop(f"the {opt.limit:g} minutes of --limit were up, and nothing was placed. Not read: {', '.join(names[len(walks):])}")
        walks.append(together.walk(s,n,tell=watch))
    if blind:=[w.name for w in walks if not len(w.p)]: stop(f"{', '.join(blind)}: no depth to go by. Leave it out")
    def told(rows,what):
        "the walks and the place of --same and --not"
        for a,b,*v in rows or []:
            a,b=(re.sub(r'\.zip$','',os.path.basename(n)) for n in (a,b))
            if odd:=[n for n in (a,b) if n not in names]: stop(f"{what}: {odd[0]} is none of the captures given: {', '.join(names)}")
            try: d,*move=map(float,v)
            except ValueError: stop(f'{what} is A B DEG X Y Z, as join prints it')
            yield a,b,places.Place(np.radians(d),move)
    def spot(name,photo,x,y):
        "the point that a pixel of a photo shows, or of the video at a second"
        import measure
        n=re.sub(r'\.zip$','',os.path.basename(name)); i=os.path.splitext(os.path.basename(photo))[0]
        if n not in names: stop(f"--spot: {n} is none of the captures given: {', '.join(names)}")
        t=measure.filmed(S[n],S[n].main_world(),float(photo))[0] if re.fullmatch(r'\d+\.\d+',photo) else next((t for t in S[n].stills.values() if i in (str(t.id),os.path.splitext(os.path.basename(t.row['photo']['file']))[0])),None)
        if t is None: stop(f'--spot: {n} has no photo {photo}')
        if t.world!=S[n].main_world(): stop(f'--spot: photo {photo} of {n} is from before the phone lost its place: take another')
        try: p=t.point_at(float(x),float(y))
        except ValueError: stop('--spot is A PHOTO X Y B PHOTO X Y, PHOTO its number or the second of the video with a point (26.2), X and Y the pixel as join prints it and point takes it')
        if p['source'] is None: stop(f'--spot: no depth in photo {photo} of {n} at {x} {y}: glass, shiny metal and what is over 15 ft away have none. Take a spot beside it')
        return n,np.array(p['position'],float)
    spots=[]
    for v in opt.spot or []:
        (a,p),(b,q)=spot(*v[:4]),spot(*v[4:])
        if a==b: stop('--spot names one thing in the photos of two walks, not of one')
        spots.append((a,b,p,q))
    try: units,rest=together.join(walks,placed,list(told(opt.same,'--same')),list(told(opt.no,'--not')),spots,watch)
    except together.Clash as e: stop(f'these answers cannot all be right, so nothing was placed:\n{e}\nLook at the photos of each again, and leave out the wrong one')
    if any(together.OVER.lower() in why.lower() for _,why,_ in rest): print(f'THE TIME WAS UP after {opt.limit:g} minutes: what was not done is listed below. What was found in the photos is kept, so it goes faster the next time. Run it again with fewer walks, or a longer --limit')
    asked=[]
    def look(q):
        "what to compare, and how to give the answer back"
        a,b,at,photos=q; n=together.answer(a,b,at)
        if photos:
            asked.append(out:=os.path.join(opt.out,f'compare-{len(asked)+1}.jpg')); cells=[]
            for w,(f,second,p) in zip((a,b),photos):
                if f: t=next(t for t in S[w].stills.values() if t.row['photo']['file']==f); im=t.photo()
                else: t,im=measure.filmed(S[w],S[w].main_world(),second)
                *xy,far=t.cam.project(p); x,y=t.to_view(*xy); cells.append((measure.ringed(t,t.upright(im),x,y,far),f'{w} {t.id}'))
                print(f"  {w}.zip {f or 'video'} (second {second:.2f}), pixel {x:.0f} {y:.0f}")
            rc.write_sheets(out,cells)
            print('  Is the ring on the same spot of the same thing in both? Rooms that are alike look alike: a scratch, an outlet, a picture or what stands there decides, a bare wall does not')
        else: print(f'  no photo can confirm this: {a} and {b} have no two that show the same thing. It stays open')
        print(f"  {'if it is' if photos else 'if the owner knows it is right'}: --same {n}      if not: --not {n}")
    os.makedirs(opt.out,exist_ok=True); print('\nFeet.')
    for u in units:
        for w,p in u.places():
            watch.say(f'writes {w.name} and its cloud')
            out=os.path.join(opt.out,w.name+'.npz'); c=fusion.kept(S[w.name],w.world,say=lambda m: None if 'used again' in m else print(f'{w.name}: {m}',flush=True)); held='xyz' if placed and u.fixed else 'z'; p=slid[w.name].moved(p.turn,p.move,held) if w.name in slid else places.Place(p.turn,p.move,held,w.world,p.drift)
            np.savez(out,th=p.turn,t=p.move,P=p.points(c['p']).astype('f4'),N=p.ways(c['n']).astype('f4'),src=np.zeros(len(c['p']),'u1'),held=p.held,**({} if p.drift is None else dict(drift=p.drift)),capture=w.id,world=w.world)
            why='its place was given' if w.name in placed else 'confirmed, or of one ARKit world with a walk whose place is' if u.fixed and placed else 'the others are laid on this one, or it was confirmed beside it' if u.fixed else f'FITS HERE, not confirmed: {u.fit}'
            print(f'{out}: turned {np.degrees(p.turn)%360:.2f} degrees, moved by x {p.move[0]:.2f}, y {p.move[1]:.2f}, z {p.move[2]:.2f}; {why}')
            if u.fixed and w.name not in placed:
                for line in places.record(p,'two photos were compared, or one ARKit world',places.elsewhere(S[w.name],w.world)): print(line)
        if not u.fixed: look(u.ask)
    for b,why,asks in rest:
        print(f'NOT PLACED {b.name}: {why}')
        for q in asks: look(q)
    if any(not u.fixed for u in units) or any(asks for *_,asks in rest): print('Rooms of one shape cannot be told apart by their walls. Look at both photos of each place, not only at the ring, and run this again with all --same and --not that you have')
    if not placed: print('These places hold among the walks, not in the house. Place one with align, then join again with --place')

def align(opt):
    *files,out=opt.files; kinds=dict(model=('.glb','.gltf','.npz'),cloud=('.ply',)); got={k:[f for f in files if f.endswith(e)] for k,e in kinds.items()}; other=[f for f in files if f not in got['model']+got['cloud']]
    its=next((f for f in other if capture_of(f)==capture_id(got['model'][0])),None) if len(other)==2 and len(got['model'])==1 and got['model'][0].endswith('.npz') else None
    if its: other.remove(its)
    if not out.endswith('.npz') or len(got['cloud'])!=1 or len(got['model'])>1 or len(other)>1: stop('align takes the model (.glb), or another walk that is placed (.npz, and its capture too if you have it), if there is one, the capture (.zip or its folder) if there is one, the cloud of roomcapture.py fuse (.ply), and last the file to write (.npz)')
    model,capture=(got['model'] or [None])[0],(other or [None])[0]; known=[known_of(f) for f in opt.face or []]
    import place as places
    if opt.drift and not capture: stop('--drift needs the capture, as each second of it has to be moved')
    if opt.drift and opt.place and not model: stop('--drift with --place lays the walk on the model or on another placed walk: give that. Without one leave --place out, and the walk is laid on itself')
    if opt.place and (model and not opt.drift or known or opt.init): stop('--place says where the walk lies: leave the model, --face and --init out. Only --drift takes a model beside it')
    if model and not opt.place and (opt.floor is None or not (opt.at or opt.init)): stop('with a model, align needs --floor, the height of the floor walked on, and --at, a box that holds the middle of the walk')
    if opt.at and not (opt.at[0]<opt.at[1] and opt.at[2]<opt.at[3]): stop('--at is X0 X1 Y0 Y1, the smaller number first')
    if opt.floor is None: opt.floor=next((v for a,sg,v in known if a==2 and sg>0),0.)
    P,N,C,src,fl,of=walk_of(capture,got['cloud'][0]); others,session=of.pop('others',[]),of.pop('session',None); print("Feet. Inches where it says in."); own=None
    if opt.drift and not model: P,N,C,src,fl,own=by_itself(session,of,P,N,C,src,fl)
    if fl is None: print('WARNING: no floor was seen: z is 0 where the phone began'); fl=opt.floor
    there=places.load(opt.place) if opt.place else None
    if there and there.world and of.get('world',there.world)!=there.world: stop(f"{opt.place} holds for world {there.world} of the walk, and this cloud is of {of['world']}")
    R=[(1.,there.turn,*there.move,None)] if there else by_model(opt,model,P,N,fl) if model else by_faces(opt,known,P,N,fl)
    if known: R=[(r[0],r[1],*onto(known,P,N,r[1],r[2:5],(.4,.2,.12,.12) if model else (.15,.1,.1)),r[5]) for r in R]
    if known and not model:                    # judged again where they came to lie: how much of the walls is on each known face
        i=np.flatnonzero(abs(N[:,2])<.15); i=i[::max(1,len(i)//300000)]
        def lies(r): p,n=rot(P[i],r[1])+r[2:5],rot(N[i],r[1]); return sum(np.sqrt(((abs(p[:,a]-v)<.08)&(n[:,a]*sg>.95)).mean()) for a,sg,v in known if a<2)
        R=sorted(((lies(r),*r[1:]) for r in R),key=lambda r:-r[0])
    good,th,*t,fit=R[0]; t=np.array(t); H,HN=rot(P,th)+t,rot(N,th)
    init=lambda r: f"--init {np.degrees(r[1])%360:.2f} {r[2]:.2f} {r[3]:.2f}"
    print(f"{out}: turned {np.degrees(th)%360:.2f} degrees, moved by x {t[0]:.2f}, y {t[1]:.2f}, z {t[2]:.2f} ({init(R[0])}). It spans {spans(H)}")
    held=''; lost=''
    if fit:
        rms,cov,share=fit; print(f"model: {100*cov:.0f}% of the cloud lies on it, typically {12*rms:.1f} in off; held by surfaces across "+', '.join(f"{a} {100*v:.0f}%" for a,v in zip('xyz',share)))
        held=''.join(a for a,v in zip('xyz',share) if v>.02)
        if cov<.08: lost=f'only {100*cov:.0f}% of the cloud lies on the model'
    elif there: held=there.held; print(f'as {opt.place} says')
    elif not known: print('no model and no --face: the walls run along x and y, z is over the floor')
    off=[]
    for a,sg,v in known:
        k=(abs(H[:,a]-v)<.5)&(HN[:,a]*sg>.9); said=[]
        for i,source in enumerate(SOURCES):
            q=H[k&(src==i),a]; near=min((p for p in (peaks(q,v-.5,v+.5)[0] if len(q)>=FEW else []) if p[1]>=.1*len(q)),key=lambda p:abs(p[0]-v),default=None)
            if near: off.append(12*abs(near[0]-v)); said.append(f"{source} {near[0]:.2f}, {12*(near[0]-v):+.1f} in, {near[1]} points")
        if said and 'xyz'[a] not in held: held+='xyz'[a]
        print(f"known face {'xyz'[a]}{'+-'[sg<0]}={v:g}: "+('; '.join(said) or 'WARNING: nothing of the cloud lies there'))
    if 'z' not in held and fl!=opt.floor: held+='z'
    if model and (loose:=[a for a in 'xy' if a not in held]): lost=', and '.join(filter(None,[lost,f"nothing holds {' and '.join(loose)}"]))
    if lost and not opt.init: stop(f'NO PLACEMENT: {lost}. Nothing is written. Is it the right model, and its right floor? Then name walls that you know with --face, or try a place yourself with --init')
    for a in 'xyz' if not there else '':
        if a not in held: print(f"WARNING: nothing held {a}: "+('the walk may lie anywhere along it. Name a face that looks along it with --face' if model or a=='z' else f'its 0 is where the phone began. Distances along {a} are good, places are not'))
    apart=lambda r: abs((np.degrees(r[1]-th)+180)%360-180)>5 or max(abs(r[2+i]-t[i]) for i in (0,1))>(.3 if model else .12)
    if second:=next((r for r in R[1:] if apart(r) and r[0]>.8*good),None):
        print(f"WARNING: a second placement fits nearly as well ({100*second[0]/good:.0f}% of the first): {init(second)}. Compare both in a cut, and choose with --init, or give a smaller --at or one more --face")
    doubt=['NOT CERTAIN, so do not record it yet: settle the second placement'] if second else []
    if session and model and model.endswith('.npz') and not there:
        import together
        for r,(words,bad) in zip([R[0]]+[second]*bool(second),seen_by(model,its,session,of['world'],[R[0]]+[second]*bool(second))):
            print(f"{'the second placement' if r is second else 'both walks'}: {words}")
            if bad and r is not second: print(f'WARNING: this place is not certain: {bad}. Look at it in a cut'); doubt.append('NOT CERTAIN, so do not record it yet: '+bad)
    if lost: print(f'NO PLACEMENT YET: {lost}. The file is written for a look at --init in a cut')
    pl=places.Place(th,t,''.join(sorted(held)),of.get('world')); slid=[]
    if own is not None: pl.drift=np.c_[own[:,:1],rot(own[:,1:4],th),own[:,4:]]; slid=[f'the phone drifted by up to {np.linalg.norm(own[:,1:4],axis=1).max():.1f} ft, which frame_moves puts right by what the walk saw twice, not by a model']
    if session: import drift,fusion
    def straight(moves):
        "the cloud again, with each camera moved back to where it was"
        pl.drift=moves; session.bend(pl); c=fusion.kept(session,of['world'],colours=C is not None); return pl.points(c['p']),pl.ways(c['n']),c.get('c'),np.zeros(len(c['p']),'u1')
    if session and own is None: drift.say_heights(session,of['world'],[f.y for f in session.floors(of['world']) if f.slope is None])
    if there and there.drift is not None and not opt.drift:
        if not session: stop(f'{opt.place} says how the walk drifted: give the capture too, as each second of it has to be moved')
        H,HN,C,src=straight(there.drift); print("The walk is put right by the moves in it, without the phone's own mesh, which cannot be")
    if opt.drift and model:
        maps=drift.looks(session,of['world'],pl)
        if len(maps)<3: stop('the capture has too little sure depth to follow a drift through it')
        moves,T,before,after,strong=drift.find(maps,*surfaces(model)); print(f'\ndrift, from {len(maps)} depth maps: {100*np.nanmean(before):.0f}% of the walls that they show lie on {model}, and {100*np.nanmean(after):.0f}% with the moves'); drift.say(moves,T,before,after,strong,[(x.id,x.t) for x in session.stills.values() if x.world==of['world']])
        if not np.nanmean(after)>np.nanmean(before)+.03: print('NO DRIFT TO SPEAK OF, as far as what was seen can tell (nothing can where a line says not held): one place is written for the whole walk')
        else:
            H,HN,C,src=straight(moves); worst=np.linalg.norm(moves[:,1:4],axis=1).max(); slid=[f'the phone drifted by up to {worst:.1f} ft, which frame_moves puts right: {100*np.nanmean(before):.0f}% of the walls seen lay on the model without, {100*np.nanmean(after):.0f}% do with it']
            print("The walk is put right by these moves, without the phone's own mesh, which cannot be. Every command that takes this file as --place uses them.\nWHERE THE MODEL IS WRONG THE WALK IS NOW WRONG WITH IT: it was laid on the model. What it shows beside the model still counts, and photos of the place decide.")
    if (not there or slid) and not lost: print('\n'.join(places.record(pl,', '.join(([f'{100*fit[1]:.0f}% of the cloud lies on the model, typically {12*fit[0]:.1f} in off'] if fit else [])+([f'known faces at most {max(off):.1f} in off'] if off else [])+doubt+slid),others)))
    np.savez(out,th=th,t=t,P=H.astype('f4'),N=HN.astype('f4'),src=src,**({} if C is None else dict(C=C.astype('u1'))),held=''.join(sorted(held)),**({} if pl.drift is None else dict(drift=pl.drift)),**of)

def sides(room,openings):
    "the faces of a room of house.json: (name, where, a point on it, the way it looks, axis or None, square feet, function that says which points of a cloud belong to it, two directions along it with their names)"
    import shapely
    g=shapely.Polygon(room['polygon_ft']); z0=room['floor_z_ft']; c=room.get('ceiling') or {}; z1=z0+c['height_ft'] if c.get('height_ft') else None; ring=list(shapely.geometry.polygon.orient(g).exterior.coords); top=(z1 or z0+7.5)-.3
    for p,q in zip(ring,ring[1:]) if room.get('kind')!='outdoor' else ():
        p,q=np.array(p),np.array(q); L=np.linalg.norm(q-p)
        if L<.3: continue
        u=(q-p)/L; n=np.array([-u[1],u[0],0.]); a=next((i for i in (0,1) if abs(n[i])>.9999),None); end=min(.3,.15*L); holes=[]
        for o in openings:
            e=np.array([o['p0_ft'],o['p1_ft']])-p
            if o['level']==room['level'] and (abs(e@n[:2])<1.2).all(): s=sorted(e@u); holes.append((s[0]-.4,s[1]+.4,o['z_base_ft']+o['sill_ft']-.4,o['z_base_ft']+o['head_ft']+.4))
        def mine(P,p=p,u=u,L=L,end=end,holes=holes):
            s=(P[:,:2]-p)@u; k=(s>end)&(s<L-end)&(P[:,2]>z0+.5)&(P[:,2]<top)
            for a0,a1,b0,b1 in holes: k&=~((s>a0)&(s<a1)&(P[:,2]>b0)&(P[:,2]<b1))          # an open door and a casing are not the wall
            return k
        lo,hi=np.minimum(p,q),np.maximum(p,q)
        yield ('slant' if a is None else 'xy'[a]+'+-'[int(n[a]<0)]),(f"x {p[0]:.1f}, y {p[1]:.1f} to x {q[0]:.1f}, y {q[1]:.1f}" if a is None else f"{'yx'[a]} {lo[1-a]:.1f}..{hi[1-a]:.1f}"),np.r_[p,0],n,a,L*(top-z0),mine,((np.r_[u,0],'along it',p@u) if a is None else (np.eye(3)[1-a],'yx'[a],0.),(np.array([0,0,1.]),'z',0.))
    flat=g.buffer(-.4); level=lambda P: shapely.contains_xy(flat,P[:,0],P[:,1])
    flat_=((np.array([1.,0,0]),'x',0.),(np.array([0,1.,0]),'y',0.))
    yield 'z+','floor',np.array([0,0,z0]),np.array([0,0,1.]),2,g.area,level,flat_
    if z1 and not c.get('sloped'): yield 'z-','ceiling',np.array([0,0,z1]),np.array([0,0,-1.]),2,g.area,level,flat_

CELL=.25                                       # feet, along a face and up it

def drawn(tris,ways,at,n,over):
    "the surface of the model that a face of a room shows: a function that gives for points how far it stands before that face, nan where the model has none"
    a,b=over[0][0],over[1][0]; e=(tris-at)@n; k=(ways@n>.9)&(e.max(1)>-.75)&(e.min(1)<.75); T=np.stack([tris[k]@a,tris[k]@b],-1)/CELL; e=e[k]; grid={}
    for q,h in zip(T,e):                       # of several, one before the other, the nearest to the room is what a walk sees
        lo,hi=np.floor(q.min(0)-.5).astype(int),np.ceil(q.max(0)+.5).astype(int); m=np.c_[q[1]-q[0],q[2]-q[0]]; det=np.linalg.det(m)
        if abs(det)<1e-9 or np.prod(hi-lo)>4e6: continue
        x,y=np.meshgrid(np.arange(lo[0],hi[0]),np.arange(lo[1],hi[1]),indexing='ij'); c=np.stack([x.ravel(),y.ravel()],1); w=(c+.5-q[0])@np.linalg.inv(m).T; on=(w>=-1e-6).all(1)&(w.sum(1)<=1+1e-6)
        for (i,j),v in zip(c[on].tolist(),(h[0]+w[on]@(h[1:]-h[0])).tolist()):
            if abs(v)<.75 and v>grid.get((i,j),-9): grid[i,j]=v
    if not grid: return lambda P: np.full(len(P),np.nan)
    c=np.array(list(grid)); lo=c.min(0); G=np.full(c.max(0)-lo+1,np.nan); G[tuple((c-lo).T)]=list(grid.values())
    def before(P):
        i,j=(np.floor(P@v/CELL).astype(int)-l for v,l in zip((a,b),lo)); ok=(i>=0)&(j>=0)&(i<G.shape[0])&(j<G.shape[1]); out=np.full(len(P),np.nan); out[ok]=G[i[ok],j[ok]]; return out
    return before

def where_of(P,mine,over):
    "over which part of a face some of its points lie: words, empty where that is nearly all of what was seen"
    c=np.floor(np.stack([P@v-zero for v,_,zero in over],1)); _,i=np.unique(c,axis=0,return_inverse=True); i=i.ravel(); n=np.bincount(i); k=n>=20; share=np.bincount(i[mine],minlength=len(n))/n; part=(share[k]>.5).mean() if k.any() else 0
    if part>.85: return 'all of it',part
    q=np.stack([P[mine]@v-zero for v,_,zero in over],1); lo,hi=np.percentile(q,[4,96],axis=0); return ', '.join(f"{name} {a:.1f}..{b:.1f}" for (_,name,_),a,b in zip(over,lo,hi)),part

def bends(P,e,over):
    "how a difference changes from one end of a face to the other, where that is an inch or more"
    s=P@over[0][0]-over[0][2]; lo,hi=np.percentile(s,[2,98])
    if hi-lo<4: return ''
    n=min(10,int((hi-lo)/1.5)); i=np.clip(((s-lo)/(hi-lo)*n).astype(int),0,n-1); v=[(j,np.median(e[i==j])) for j in range(n) if (i==j).sum()>=FEW]
    if len(v)<3: return ''
    a,b=np.polyfit(*np.array(v).T,1); two=12*(b-.5*a),12*(b+(n-.5)*a); return f"; {two[0]:+.1f} in at {over[0][1]} {lo:.1f}, {two[1]:+.1f} in at {hi:.1f}" if abs(two[1]-two[0])>1 else ''

def faces(opt):
    try:
        with open(opt.house) as h: d=json.load(h)
        rooms=[r for r in d['places'] if r['polygon_ft'] is not None]; openings=d['openings']
    except FileNotFoundError: stop(f'there is no file {opt.house}')
    except (OSError,ValueError,KeyError,TypeError): stop(f'{opt.house} is no house.json: model/build.py writes it beside house.glb')
    if opt.room:
        names=[r['slug'] for r in rooms]; rooms=[r for r in rooms if r['slug']==opt.room]
        if not rooms: stop(f"no room is called {opt.room}. There are {', '.join(names)}")
    layers=[f for f in opt.walks if f.endswith(('.glb','.gltf'))]; beside=os.path.join(os.path.dirname(opt.house),'house.glb')
    if os.path.isfile(beside): layers.insert(0,beside)
    W=list(clouds([f for f in opt.walks if f not in layers])); wide=max((len(w.name) for w in W),default=0); off={}; shown=0
    if not W: stop('faces needs a placed walk (.npz)')
    for w in W:
        if not {'x','y'}<=set(w.held): stop(f'{w.name} has no place in the house: align it with the model, or with a --face along x and one along y')
    print('Feet; the difference is scan less model, in inches. photo: fused depth of photos and recording. mesh: the phone\'s own mesh. also: a second surface within 9 in, with at least a quarter of the points.')
    if layers:
        M=[m for f in layers for _,m in geoms(f)]; tris=np.concatenate([m.triangles for m in M]); ways=np.concatenate([m.face_normals for m in M])
        print(f"model: the foremost surface that is drawn there, a part too, in {', '.join(map(os.path.basename,layers))}.")
    else: print('NO house.glb BESIDE IT: the model is only the outline of each room here. A wall that is drawn as a part of its own reads as off by as much as it stands before that.')
    for room in rooms:
        x=np.array(room['polygon_ft']); near=[]
        for w in W:
            k=((w.P[:,:2]>x.min(0)-1)&(w.P[:,:2]<x.max(0)+1)).all(1); near.append((w.name,w.P[k].astype(float),w.N[k],w.src[k]))
        rows,unseen,bare=[],[],[]
        for name,where,at,n,a,area,mine,over in sides(room,openings):
            seen=False; before=drawn(tris,ways,at,n,over) if layers else None; value=lambda e: at[a]+n[a]*e if a is not None else e
            for walk,P,N,src in near:
                e=(P-at)@n; k=(abs(e)<(1.5 if layers else .75))&(N@n>.9); k[k]=mine(P[k]); front=np.zeros(len(P))
                if layers and k.any():
                    front[k]=before(P[k]); no=np.isnan(front)
                    if no.sum()>.5*k.sum() and k.sum()>=10*area and f'{name} {where}' not in bare: bare.append(f'{name} {where}')
                    k&=~no
                k&=abs(e-front)<.75
                for i,source in enumerate(SOURCES):
                    j=np.flatnonzero(k&(src==i)); d=(e-front)[j]; found=peaks(d,-.75,.75)[0] if len(j)>=FEW else []
                    found.sort(key=lambda p:-p[1])
                    if not found or found[0][1]<10*area: continue                 # a face seen whole has a few hundred points a square foot
                    q=j[found[0][4]]; stands=float(np.median(front[q])); m=value(stands); sign=1 if a is None else n[a]; inch=12*sign*found[0][0]; v=value(stands+found[0][0]); seen=True; part,_=where_of(P[j],found[0][4],over)
                    if a is not None: off.setdefault((walk,source),{}).setdefault('xyz'[a],[]).append(inch)
                    rows.append(f"  {name:5} {where:{44 if a is None else 16}} {'' if a is None else f'{m:8.2f}'}  {walk:{wide}}  {source:5} {'' if a is None else f'{v:8.2f}'} {inch:+6.1f} in {found[0][1]:7}  {part}{bends(P[q],sign*d[found[0][4]],over)}"+(f"; a part {12*abs(stands):.0f} in {'before' if stands>0 else 'behind'} the outline, which is {inch+12*sign*stands:+.1f} in off" if abs(stands)>.08 else '')
                                +''.join(f"   also {12*sign*p[0]:+.1f} in ({p[1]}) {where_of(P[j],p[4],over)[0]}" for p in found[1:3] if p[1]>=.25*found[0][1]))
            if not seen and f'{name} {where}' not in bare: unseen.append(f'{name} {where}')
        if rows or bare or opt.room:
            shown+=1; print(f"\n{room['slug']} ({room['level']})"); 
            if rows: print(f"  {'face':5} {'from..to':16} {'model':>8}  {'walk':{wide}}  source {'scan':>7}  off        points  over"); print('\n'.join(rows))
            if any(x.lstrip().startswith('slant') for x in rows): print('  slant: a wall along neither x nor y; its difference is + into the room; along it: feet from the first corner named')
            if (room.get('ceiling') or {}).get('sloped'): print('  its ceiling slopes: ask face with --fit')
            if bare: print('  A WALK SHOWS A SURFACE WHERE THE MODEL HAS NONE within 9 in: '+', '.join(bare))
            if unseen: print('  not seen, or less than a twentieth of it: '+', '.join(unseen))
    if not shown: stop('no walk shows a face of the model: is it placed in this house?')
    print()
    for (walk,source),by in off.items(): print(f"{walk} {source}: the middle of all its differences is "+', '.join(f"{a} {np.median(v):+.1f} in ({len(v)} faces)" for a,v in sorted(by.items())))
    print('Where most faces of an axis are off by the same, the walk lies there and not the walls: take that off first.')

def find(opt):
    import shapely,trimesh
    from scipy.spatial import cKDTree
    from scipy.ndimage import binary_closing,distance_transform_cdt
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from shapely.geometry import Polygon,Point
    for f in [*opt.walks,opt.items,opt.drawn]:
        if f and not os.path.isfile(f): stop(f'there is no file {f}')
    SIZE=.5; its={}; FZ={int(a):float(b) for a,b in (x.split('=') for x in opt.floors.split(','))}
    for l in (open(opt.items) if opt.items else []):
        i=json.loads(l); its[i['code']]=i
    def samples(m,d,c,seed=1):
        p,i=trimesh.sample.sample_surface(m,max(20,min(int(m.area*d),c)),seed=seed); return p,m.face_normals[i]
    MS,MN=[],[]
    for n,m in geoms(opt.model):
        if not opt.outside and re.match(opt.skip,n): continue
        p,q=samples(m,90,400000); MS.append(p); MN.append(q)
    MS=np.concatenate(MS); MN=np.concatenate(MN)
    # planes of the model: same direction and same distance
    key=np.c_[np.round(MN*20),np.round(np.einsum('ij,ij->i',MS,MN)/.04)]; _,MG=np.unique(key,axis=0,return_inverse=True); MG=MG.ravel()
    tree=cKDTree(np.c_[MS,MN*1.5])
    ent={}; ES=[]; EC=[]
    for n,m in (geoms(opt.drawn) if opt.drawn else []):
        c=re.findall(r'\(([A-Z]{2}-\d+)\)',n)
        if not c or its.get(c[-1],{}).get('type') in ('area','site'): continue
        ent.setdefault(c[-1],[]).append(m.bounds); p,_=samples(m,120,30000); ES.append(p); EC+= [c[-1]]*len(p)
    EB={k:np.array([np.min([b[0] for b in v],0),np.max([b[1] for b in v],0)]) for k,v in ent.items()}
    et=cKDTree(np.concatenate(ES) if ES else np.full((1,3),1e6)); EC=np.array(EC or ['-'])
    rooms=[(i['name'],i['geom']['level'],Polygon(i['geom']['outline'])) for i in its.values() if i['type']=='area' and (i.get('geom') or {}).get('outline')]
    def span(lv):
        up=[z for l,z in FZ.items() if l>lv]; return FZ[lv]-2.6,(min(up) if up else FZ[lv]+10)
    def room(p):
        r=[(g.distance(Point(p[:2])),n) for n,lv,g in rooms if span(lv)[0]+1.9<p[2]<span(lv)[1]]
        if not r: return '-'
        d,n=min(r); return n if d<.01 else f'{n} +{d:.1f}ft'
    parts,whole=[],[]
    def inside(P,d=1.5):
        if not rooms: return np.ones(len(P),bool)
        k=np.zeros(len(P),bool)
        for n,lv,g in rooms:
            lo,hi=span(lv); k|=shapely.contains_xy(g.buffer(d),P[:,0],P[:,1])&(P[:,2]>lo)&(P[:,2]<hi)
        return k
    def explained(P,N,src,cp):
        "share of drift taken out, plane by plane"
        d,i=tree.query(np.c_[P,N*1.5],distance_upper_bound=1.2,workers=-1); ok=np.isfinite(d); e=np.full(len(P),np.nan); g=np.full(len(P),-1)
        j=i[ok]; c=np.einsum('ij,ij->i',N[ok],MN[j]); e[ok]=np.einsum('ij,ij->i',P[ok]-MS[j],MN[j]); lat=np.linalg.norm(P[ok]-MS[j]-e[ok][:,None]*MN[j],axis=1); bad=(c<.85)|(lat>.35); k=np.flatnonzero(ok); e[k[bad]]=np.nan; g[ok]=MG[j]
        drift=np.zeros(len(P)); v=np.isfinite(e)&(abs(e)<.5); info={}
        def mode(x):
            h,b=np.histogram(x,np.arange(-.5,.52,.02)); h=np.convolve(h,[1,2,3,2,1],'same'); return b[h.argmax()]+.01
        for s_ in (0,1):                               # photos' depth and the phone's mesh drift apart from each other
            w=np.flatnonzero(v&(src==s_)); o=w[np.argsort(g[w])]
            for a in np.split(o,np.flatnonzero(np.diff(g[o]))+1):
                if len(a)<150: continue
                m=mode(e[a]); drift[a]=m; info[int(g[a[0]]),s_]=m
                if abs(m)>.2 and len(a)>1500: whole.append((cp,s_,round(float(m)*12,1),P[a].mean(0).round(1).tolist(),np.percentile(P[a],[3,97],axis=0).round(1).tolist(),N[a].mean(0).round(1).tolist()))
                nz=abs(N[a[0],2])>.7; t=np.floor(P[a][:,:2 if nz else 2]/5).astype(int); _,ti=np.unique(t,axis=0,return_inverse=True); ti=ti.ravel()   # pieces 5 ft long, whole height
                for q in range(ti.max()+1):
                    b=a[ti==q]
                    if len(b)>400:
                        r=mode(e[b]); drift[b]=r
                        if abs(r-m)>.15: parts.append((cp,s_,round(float(r-m)*12,1),P[b].mean(0).round(1).tolist(),np.percentile(P[b],[3,97],axis=0).round(1).tolist(),N[b].mean(0).round(1).tolist()))
        x=np.isfinite(e)&(abs(e-drift)<opt.off); return x,e-drift,info
    def run(cp):
        h=np.load(cp); P,N,src=h['P'].astype(float),h['N'].astype(float),h['src']; C=h['C'] if 'C' in h else None
        v=firsts(np.c_[np.floor(P/.05),np.round(N)]); P,N,src=P[v],N[v],src[v]; C=None if C is None else C[v]
        x,e,info=explained(P,N,src,cp)
        de,ie=et.query(P,distance_upper_bound=.3,workers=-1); x|=np.isfinite(de)
        for k,b in EB.items():
            if its.get(k,{}).get('type')=='opening': b=b+[[-.35]*3,[.35]*3]
            x|=((P>b[0]-.15)&(P<b[1]+.15)).all(1)
        # only what is near the house: within 3 ft of a surface of the model
        dm,_=cKDTree(MS[::4]).query(P,distance_upper_bound=3,workers=-1); near=np.isfinite(dm); here=(~inside(P,.7)) if opt.outside and rooms else inside(P); keep=~x&near&here; Q,M,sr=P[keep],N[keep],src[keep]; K=None if C is None else C[keep]
        tally.append((len(Q),(~x&~keep).sum())); print(f"{os.path.basename(cp)}: {len(P)} points; {100*x.mean():.0f}% explained; not looked at: {(~x&~near).sum()} over 3 ft from the model, {(~x&near&~here).sum()} {'inside the rooms' if opt.outside else 'outside of the rooms'}; {len(Q)} left to look through")
        T=cKDTree(np.c_[Q/.17,M/.3]); pr=T.query_pairs(1.,output_type='ndarray'); n,lab=connected_components(coo_matrix((np.ones(len(pr)),(pr[:,0],pr[:,1])),(len(Q),len(Q))),False)
        cnt=np.bincount(lab); out=[]
        o=np.argsort(lab,kind='stable'); st=np.r_[0,np.cumsum(cnt)]
        for L in np.flatnonzero(cnt>60):
            I=o[st[L]:st[L+1]]
            for _ in range(4):                       # peel flat pieces off a connected lump
                if len(I)<60: break
                q,m=Q[I],M[I]; rng=np.random.default_rng(0); best=None
                for s in rng.integers(0,len(I),40):
                    k=(abs((q-q[s])@m[s])<.06)&(m@m[s]>.93)
                    if best is None or k.sum()>best.sum(): best=k
                if best.sum()<60: break
                w=q[best]; c=w.mean(0); nn=np.linalg.svd(w-c,full_matrices=False)[2][2]; nn*=np.sign(nn@m[best].mean(0)); k=(abs((q-c)@nn)<.07)&(m@nn>.88); w=q[k]
                if k.sum()>=60:
                    a=np.array([0,0,1.]) if abs(nn[2])<.7 else np.array([0,1.,0]); u=np.cross(a,nn); u/=np.linalg.norm(u); vv=np.cross(nn,u); U=np.c_[(w-c)@u,(w-c)@vv]; cell=np.unique(np.floor(U/.1).astype(int),axis=0); ar=len(cell)*.01
                    lo,hi=np.percentile(U,[2,98],axis=0); ext=hi-lo; fill=ar/max(ext.prod(),1e-6)
                    # thickest part: how big a square fits
                    z=cell-cell.min(0)+1; im=np.zeros(z.max(0)+2,bool); im[z[:,0],z[:,1]]=1
                    im=binary_closing(im,np.ones((3,3))); thick=(2*distance_transform_cdt(im,'chessboard').max()-1)*.1
                    if ext.min()>=SIZE-.08 and thick>=.4 and ar>=.25 and (np.sort(abs(nn))[2]>.97 or ar>.8):
                        out.append(dict(c=w.mean(0).round(2).tolist(),n=nn.round(2).tolist(),lo=np.percentile(w,2,axis=0).round(2).tolist(),hi=np.percentile(w,98,axis=0).round(2).tolist(),size=ext.round(2).tolist(),area=round(ar,2),fill=round(fill,2),pts=int(k.sum()),photo=round(float((sr[I[k]]==0).mean()),2),rgb=K[I[k]][sr[I[k]]==0].mean(0).round().tolist() if K is not None and (sr[I[k]]==0).any() else None))
                I=I[~(k|best)]
        # nearest parallel model face, its offset (minus is behind), and the nearest record
        for f in out:
            c,n=np.array(f['c']),np.array(f['n']); g=MN@n>.95; dd=(c-MS[g])@n; l=np.linalg.norm(MS[g]+dd[:,None]*n-c,axis=1); s=np.where(l<1.2,abs(dd),9e9) 
            f['off_in']=round(float(dd[s.argmin()])*12,1) if len(s) and s.min()<6 else None
            dr=et.query(c); f['near']=f"{EC[dr[1]]} {its.get(EC[dr[1]],{}).get('name','?')[:28]} {dr[0]:.1f}" if opt.drawn else '-'
            f['room']=room(c+n*.25); f['cap']=os.path.basename(cp).rsplit('.',1)[0]
        return out
    if not rooms: print(f"No rooms: --items gives them. So what is inside the house and what is outside is looked at alike{', also with --outside' if opt.outside else ''}, within 3 ft of the model.")
    tally=[]; L=[f for c in opt.walks for f in run(c)]
    if not L:
        left,away=sum(b for b,_ in tally),sum(c for _,c in tally)
        if away and not left: stop(f'NOTHING WAS COMPARED: all {away} points that the model does not explain lie outside of what was looked at. Is this the model of the place that was walked, and is the walk placed in it?')
        json.dump([],open(opt.out,'w')); return print(f'nothing found: {left} points are left, and no flat piece of 6 in or more among them')
    lo=np.array([f['lo'] for f in L]); hi=np.array([f['hi'] for f in L]); n=len(L); p=list(range(n))
    def r(i):
        while p[i]!=i: p[i]=p[p[i]]; i=p[i]
        return i
    for i in range(n):
        for j in range(i):
            same=np.dot(L[i]['n'],L[j]['n'])>.93; g=.1 if same else .12
            if (lo[i]-g<hi[j]).all() and (lo[j]-g<hi[i]).all() : p[r(i)]=r(j)
    G={}
    for i in range(n): G.setdefault(r(i),[]).append(L[i])
    R=[]
    for v in G.values():
        by={}
        for f in v: by.setdefault(f['cap'],0); by[f['cap']]+=f['area']
        R.append((max(by.values()),by,v))
    R.sort(key=lambda t:-t[0]); json.dump([x[2] for x in R],open(opt.out,'w'))
    for k,(a,by,v) in enumerate(R):
        A=np.min([f['lo'] for f in v],0); H=np.max([f['hi'] for f in v],0); v.sort(key=lambda f:-f['area'])
        print(f"#{k} {a:.1f}ft2 {({c:round(x,1) for c,x in by.items()})} x {A[0]}..{H[0]} y {A[1]}..{H[1]} z {A[2]}..{H[2]} | {v[0]['room']} | near {v[0]['near']}")
        for f in v[:3]: print(f"      n{f['n']} {f['lo']}..{f['hi']} {f['area']} off {f['off_in']} {f['cap']} ph{f['photo']}")
    for c,s_,e,mid,b,n_ in sorted(whole,key=lambda x:-abs(x[2])): print(f"whole wall off the model by {e:+.1f} in (+ is into the room): {os.path.basename(c)} {'mesh' if s_ else 'photos'} {b[0]}..{b[1]} facing {n_}")
    for c,s_,e,mid,_,n_ in parts: print(f"wall part off the rest of its wall by {e:+.1f} in: {os.path.basename(c)} {'mesh' if s_ else 'photos'} at {mid} facing {n_}")

def cut_of(text):
    "'WALK.npz,WALK2.npz;x|y|z;AT;HALF;A0,A1;B0,B1' as files, axis, place, half the thickness and the two ranges"
    try:
        files,ax,at,th,A,B=text.split(';'); at,th=float(at),float(th); R=[[float(v) for v in r.split(',')] for r in (A,B)]
        if all(files.split(',')) and th>0 and np.isfinite([at,th,*R[0],*R[1]]).all() and all(len(r)==2 and r[0]<r[1] for r in R): return files.split(','),'xyz'.index(ax.strip()),at,th,*R
    except ValueError: pass
    stop(f"cannot read the cut '{text}': write 'WALK.npz;z;AT;HALF;X0,X1;Y0,Y1' in feet, the smaller number first: the axis cut across, where, half the thickness, then from,to along the other two axes")

SCALE=np.array([(40,60,200),(0,160,190),(60,170,60),(230,170,0),(210,30,30)],float)          # low to high

def cut(opt):
    from PIL import Image,ImageDraw
    files=[a for a in opt.what if ';' not in a]; cuts=[(a,*cut_of(a)) for a in opt.what if ';' in a]
    if not cuts or len(files) not in (1,2): stop("name the picture and a cut, and before them the model if there is one: missed.py cut [house.glb] cut.png 'WALK.npz;z;4;.15;0,15;-20,-5'")
    *model,out=files
    if not re.search(r'\.(png|jpe?g)$',out,re.I): stop(f'the picture has to end in .png or .jpg, not {out}')
    if model: import trimesh
    MM=[m for n,m in geoms(model[0]) if not n.startswith('site')] if model else []
    all_=list(dict.fromkeys(f for c in cuts for f in c[1])); H=dict(zip(all_,clouds(all_))); ims=[]
    for w in H.values():
        if opt.color=='photo' and w.C is None: stop(f'{w.name} has no colours: leave --color out, or begin with a cloud that has them: roomcapture.py fuse CAPTURE.zip cloud.ply color')
    for a,caps,ax,at,th,A,B in cuts:
        o=[i for i in range(3) if i!=ax]; q=min(700/(A[1]-A[0]),620/(B[1]-B[0])); w,h=int((A[1]-A[0])*q)+1,int((B[1]-B[0])*q)+1; paint=np.zeros((h,w,3)); n=0
        for col,src in (((1,.6,.2),1),((.2,.5,1),0)):                    # the mesh first: a colour of a photo goes over it
            for c in (H[f] for f in caps):
                k=(abs(c.P[:,ax]-at)<th)&(c.src==src); p=c.P[k]; k2=(p[:,o[0]]>A[0])&(p[:,o[0]]<A[1])&(p[:,o[1]]>B[0])&(p[:,o[1]]<B[1]); p=p[k2]; n+=len(p)
                if not len(p): continue
                y,x=((B[1]-p[:,o[1]])*q).astype(int),((p[:,o[0]]-A[0])*q).astype(int)
                if opt.color=='source':
                    I=np.zeros((h,w)); np.add.at(I,(y,x),1); I=np.clip(I/np.percentile(I[I>0],80),0,1); paint+=I[...,None]*(1-np.array(col)); continue
                rgb=c.C[k][k2].astype(float) if opt.color=='photo' else np.stack([np.interp((p[:,ax]-at+th)/(2*th),np.linspace(0,1,len(SCALE)),s) for s in SCALE.T],1)
                S,m=np.zeros((h,w,3)),np.zeros((h,w))
                for dy in (0,1):
                    for dx in (0,1): i=np.minimum(y+dy,h-1),np.minimum(x+dx,w-1); np.add.at(S,i,rgb); np.add.at(m,i,1)
                paint[m>0]=1-S[m>0]/m[m>0][:,None]/255
        I=Image.fromarray((255*(1-np.clip(paint,0,1))).astype('u1')); d=ImageDraw.Draw(I); X=lambda v:(v-A[0])*q; Y=lambda v:(B[1]-v)*q
        every=1 if q>=20 else 5 if q>=4 else 20; marks=lambda r: range(int(np.ceil(r[0]/every))*every,int(np.floor(r[1]))+1,every)
        for v in marks(A): d.line([X(v),0,X(v),h],fill=(225,225,225)); d.text((X(v)+1,h-14),str(v),fill=(0,120,0),font_size=12)
        for v in marks(B): d.line([0,Y(v),w,Y(v)],fill=(225,225,225)); d.text((1,Y(v)),str(v),fill=(0,120,0),font_size=12)
        nn=np.zeros(3); nn[ax]=1; oo=np.zeros(3); oo[ax]=at
        for m in MM:
            for sg in trimesh.intersections.mesh_plane(m,nn,oo): d.line([X(sg[0][o[0]]),Y(sg[0][o[1]]),X(sg[1][o[0]]),Y(sg[1][o[1]])],fill=(210,0,0))
        d.text((20,2),','.join(H[f].name for f in caps)+' '+a.split(';',1)[1],fill=0,font_size=13)
        if opt.color=='height':
            for i,c in enumerate(SCALE): d.text((20+60*i,18),f"{'xyz'[ax]} {at-th+2*th*i/(len(SCALE)-1):.2f}",fill=tuple(c.astype(int)),font_size=13)
        print(f"{','.join(H[f].name for f in caps)}: {'xyz'[ax]} {at-th:g}..{at+th:g}, {'xyz'[o[0]]} to the right, {'xyz'[o[1]]} up, a line every {every} ft: {n} points"+('' if n else f'. None in this cut; the cloud spans {spans(H[caps[0]].P)}'))
        C=Image.new('RGB',(710,640),'white'); C.paste(I); ims.append(C)
    nc=min(3,len(ims)); s=Image.new('RGB',(710*nc,640*((len(ims)+nc-1)//nc)),'white')
    for i,c in enumerate(ims): s.paste(c,(710*(i%nc),640*(i//nc)))
    try: s.save(out)
    except OSError as e: stop(f'cannot write {out}: {e.strerror}')
    print(out+{'source':': blue is photo depth, orange the mesh','photo':': the colours of the photos; grey is mesh that no photo colours','height':': the colour says where in the thickness of the cut a point is'}[opt.color]+('; red lines are the model' if model else ''))

def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter); s=p.add_subparsers(dest='cmd',required=True)
    a=s.add_parser('align',formatter_class=argparse.RawDescriptionHelpFormatter,help='place a cloud in the house',description="""Places the cloud of a walk or a photo in the house, and writes it with the phone's mesh as OUT.npz for face, cut, find and faces.

  missed.py align house.glb CP-3.zip cloud.ply walk.npz --floor 0 --at 5 20 -20 -5                by the walls of the model
  missed.py align CP-3.zip cloud.ply closet.npz --face 'x+=12.5' --face 'x-=15.5' --face 'y-=-3'  by walls that are known: a closet, one photo
  missed.py align CP-3.zip cloud.ply walk.npz --place cp3.json                                    where the catalog's record says it is
  missed.py align house.glb CP-3.zip cloud.ply walk.npz --place cp3.json --drift                  a long walk that slides: each few seconds by themselves
  missed.py align CP-3.zip cloud.ply walk.npz --drift                                             the same without a model: they are laid on what the walk saw twice
  missed.py align walk.npz CP-4.zip cloud4.ply walk4.npz --floor 0 --at 5 20 -20 -5               by another walk that is placed
  missed.py align a.npz A.zip B.zip cloud.ply b.npz --floor 0 --at 5 20 -20 -5                 the same, and the cameras of both say whether they look through walls
  missed.py align CP-3.zip cloud.ply room.npz                                                      no place in the house: walls along x and y, z over the floor

The files may come in any order, but for OUT.npz, which is last. Without the zip there is no phone mesh. With a model and --face, the model finds the place and the faces correct it.""")
    a.add_argument('files',nargs='+',metavar='FILE',help='[MODEL.glb | PLACED.npz [ITS_CAPTURE.zip]] [CAPTURE.zip] CLOUD.ply OUT.npz')
    a.add_argument('--floor',type=float,metavar='Z',help='height in the house of the floor walked on, in feet; needed with a model, else 0'); a.add_argument('--at',type=float,nargs=4,metavar=('X0','X1','Y0','Y1'),help='box in the house that holds the middle of the walk; needed with a model')
    a.add_argument('--face',action='append',metavar="'x+=12.5'",help='a surface whose place is known: axis, side it looks to, place in feet. May be given several times'); a.add_argument('--place',metavar='FILE',help="where the walk lies, if that is known: the capture's record from catalog_get as JSON with frame_x, frame_y, frame_z and frame_rotation, or a walk.npz. Then nothing is fitted"); a.add_argument('--init',type=float,nargs=3,metavar=('DEG','X','Y'),help='turn and move to begin with, as align prints them: no search'); a.add_argument('--drift',action='store_true',help='a long walk slides away from its place by inches, or by feet outdoors: moves each few seconds of it onto the model or the other walk by itself; without either, onto what the walk itself saw at other times. Along a long wall nothing holds a walk, and it says where. Needs the capture, and can take two minutes: run it in the background')
    a=s.add_parser('join',formatter_class=argparse.RawDescriptionHelpFormatter,help='several walks beside each other, without a model',description="""Places walks of one storey beside each other, and writes OUTDIR/CAPTURE.npz for each, as align does.

  missed.py join placed A.zip B.zip C.zip                                       no place in the house: the largest walk lies along x and y
  missed.py join placed A.zip B.zip C.zip --place a.npz                         A was placed by align, and the others go on it
  missed.py join placed A.zip B.zip C.zip --place b.npz                         B slid, and align --drift put it right without a place: it is laid down as b.npz has it

A walk fits where both saw the same walls in both directions, do not look through each other's, and nothing fits a second place. Rooms of one shape still look
alike, so each place names two photos, with a ring on one spot in both: OUTDIR/compare-1.jpg and on. Answer with --same or --not, as printed, and run it again. Answers
that contradict each other, or what the walks saw, are refused. All others are listed, with what would help. Walks of one ARKit world stay together. Two storeys are two runs, each with the walk over the stairs: rooms above each other look alike.""")
    a.add_argument('out',metavar='OUTDIR'); a.add_argument('captures',nargs='+',metavar='CAPTURE.zip'); a.add_argument('--place',action='append',metavar='WALK.npz',help='the file of align for one of these walks: one with a place in the house stays there, one without is only put right for its drift. May be given several times')
    for flag,what in (('--same','a place that two photos confirmed'),('--not','a place that they ruled out: the next one is looked for')): a.add_argument(flag,dest='no' if flag=='--not' else 'same',action='append',nargs=6,metavar=('A','B','DEG','X','Y','Z'),help=what+', as join printed it. May be given several times')
    a.add_argument('--spot',action='append',nargs=8,metavar=('A','PHOTO','X','Y','B','PHOTO','X','Y'),help='one thing that a photo of each shows: PHOTO is its number, or a second of the video with a point (26.2), and X Y the pixel as roomcapture.py point takes it. Two such spots, 3 ft or more apart, say where a walk lies; one is enough where the walls say how it is turned')
    a.add_argument('--limit',type=float,default=60,metavar='MINUTES',help='when to end it (default 60): what was placed by then stays, and the rest is listed as not done. Writing the clouds of the placed walks comes after that, and is not counted')
    a=s.add_parser('faces',formatter_class=argparse.RawDescriptionHelpFormatter,help='each wall, floor and ceiling of the model beside the scan',description="""Each wall, floor and ceiling of the model's rooms beside where the walks have it, one line for each walk and source.

  missed.py faces house.json walk.npz walk2.npz --room kitchen

house.json is what model/build.py writes, with house.glb beside it: the scan is compared with the foremost surface that is drawn at each face of a room,
so a wall that is a part of its own counts. Give the .glb of further layers too, where furniture or equipment hides a wall. Each line says whether all of
the face is off, or over which stretch and height. A wall is looked for within 9 in of the model, and doors and windows are left out. What was not seen is listed.""")
    a.add_argument('house',metavar='house.json'); a.add_argument('walks',nargs='+',metavar='WALK.npz',help='walks that align placed in the house, and the .glb of further layers of the model'); a.add_argument('--room',metavar='SLUG',help='only this room; without it, all rooms of which something was seen')
    a=s.add_parser('find'); a.add_argument('model'); a.add_argument('out'); a.add_argument('walks',nargs='+'); a.add_argument('--items'); a.add_argument('--drawn'); a.add_argument('--floors',default='0=0'); a.add_argument('--off',type=float,default=.21,help='feet from a surface that still count as that surface'); a.add_argument('--outside',action='store_true'); a.add_argument('--skip',default='(site|foundation)')
    a=s.add_parser('cut',formatter_class=argparse.RawDescriptionHelpFormatter,help='a thin cut through clouds, as a picture',description="""A thin cut through one or more clouds, as a picture; several cuts go on one sheet.

  missed.py cut house.glb cut.png 'walk.npz;z;4;.15;0,15;-20,-5'                     a plan at 4 ft, over the lines of the model
  missed.py cut cut.png 'walk.npz,walk2.npz;x;8;.3;-20,-5;0,9' --color photo         a section in the photos' colours, no model
  missed.py cut plan.png 'cloud.ply;z;0;3;-9,9;-9,9' --color height                  a cloud of roomcapture.py fuse that is not placed yet

A cut is FILES;AXIS;AT;HALF;FROM,TO;FROM,TO in feet: the axis cut across, where, half the thickness, and the ranges along the other two axes.""")
    a.add_argument('what',nargs='+',metavar='MODEL.glb | OUT.png | CUT',help='the model if there is one, the picture to write, the cuts')
    a.add_argument('--color',choices=('source','photo','height'),default='source',help="source (default): photo depth blue, the phone's mesh orange. photo: the colours of the photos. height: by the place within the thickness of the cut, which in a plan is the height")
    a=s.add_parser('face',formatter_class=argparse.RawDescriptionHelpFormatter,help='where the surfaces in a box are, as numbers',description="""Where the surfaces in a box are, one line for each walk, source and surface.

  missed.py face walk.npz walk2.npz 'x+;9,11;-20,-4;1,7'     the wall near x 10 that looks toward larger x
  missed.py face walk.npz 'z+;0,3;-9,-1;-9,1'                the treads of a flight, one line each
  missed.py face walk.npz 'z-;0,9;-9,-1;4,9' --fit           a sloped ceiling: its slope and direction
  missed.py face walk.npz 'z+;-20,20;-40,-5;-3,2' --step 2   heights of the ground as a table

Two lines with the same extent and an inch or two between them can be one wall that the walk saw twice, with drift.""")
    a.add_argument('what',nargs='+',metavar='WALK.npz | BOX',help="walks from align, and boxes: the axis and side the surface looks to, then from,to in feet for x, y and z"); g=a.add_mutually_exclusive_group()
    g.add_argument('--fit',action='store_true',help='the largest flat piece, tilted up to 60 degrees from the axis'); g.add_argument('--step',type=float,metavar='FEET',help='a table of medians over the box, one cell every FEET')
    for q in s.choices.values(): q._negative_number_matcher=re.compile(r'^-[\d.]')
    opt=p.parse_args()
    try: dict(face=face,faces=faces,align=align,join=join,find=find,cut=cut)[opt.cmd](opt)
    except BrokenPipeError: os.dup2(os.open(os.devnull,os.O_WRONLY),1)          # head has read enough
    except Exception as e:
        t=e.__traceback__
        while t.tb_next: t=t.tb_next
        stop(f"{opt.cmd} failed in {os.path.basename(t.tb_frame.f_code.co_filename)} line {t.tb_lineno}, {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}. Check the files you gave; if they are right, report this line with feedback_send")
if __name__=='__main__': main()
