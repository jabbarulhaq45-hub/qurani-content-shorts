"""Render verified, timed captions over a new local scene. No network calls."""
import argparse
import ast
import hashlib
import json
import math
from pathlib import Path
import re
import runpy
import subprocess as sp
import unicodedata as ud

from fontTools.ttLib import TTFont
from PIL import ImageChops, Image, ImageDraw, ImageFont, features

FRAME = (1080, 1920)
FPS = 30
FIELDS = ('environment','layout','typography','palette','motion','transition')


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    return Path(path).read_text(encoding='utf-8')


def tokens(s):
    out = []
    for w in ud.normalize('NFC', s).split():
        if out and all(ud.category(c).startswith('M') for c in w):
            out[-1] += w
        else:
            out.append(w)
    return out


def label(s):
    return ' '.join(s.casefold().split())


def validate(p, refs, history, duration):
    langs = p['languages']
    require(len(set(langs)) == len(langs) <= 2 and not set(langs) & {'ar','active','mark'}, 'Choose up to two translation languages')
    require(isinstance(p['id'], str) and p['id'].strip(), 'Use a new project ID')
    d = p['design']
    for key in FIELDS:
        require(label(d[key]), 'Describe the new '+key)
        for old in history:
            if old['id'] != p['id']:
                require(label(d[key]) != label(old['design'][key]), 'Redesign the '+key)
    require(refs and p['cues'], 'Missing source or cues')
    require(all(isinstance(k,str) and k.strip() for k in langs),'Missing language code')
    expected = []
    for i, ref in enumerate(refs):
        require(ref['ref'].strip() and ref['source'].strip() and ref['check_source'].strip()
                and label(ref['source']) != label(ref['check_source']), 'Two distinct checks required for '+str(i))
        words = tokens(ref['text'])
        require(words and words == tokens(ref['checked_text']), 'Arabic sources disagree at '+ref['ref'])
        for w in words:
            require(any('ARABIC LETTER' in ud.name(c,'') for c in w)
                    and all(ud.category(c)[0] in 'LM' and 'ARABIC' in ud.name(c,'') for c in w),
                    'Check the source token '+repr(w))
        expected.extend((i,w) for w in words)
    actual = []
    prev = -1
    for i,c in enumerate(p['cues']):
        require(type(c['passage']) is int and 0<=c['passage']<len(refs),'Missing reference')
        words = c['words']
        starts = c['starts']
        require(len(starts) == len(words) > 0, 'Missing timed word at cue '+str(i))
        require(1 <= len(c['lines']) <= 2 and sum(c['lines']) == len(words)
                and all(type(n) is int and n>0 for n in c['lines']), 'Arabic line counts at cue '+str(i))
        require(set(c['meanings']) == set(langs), 'Translation keys at cue '+str(i))
        for lines in c['meanings'].values():
            require(isinstance(lines,list) and 1<=len(lines)<=2 and all(v.strip() and '\n' not in v for v in lines), 'Check translation lines')
        for w,t in zip(words,starts):
            require(math.isfinite(t) and 0<=t<duration and t-prev>=1/FPS, 'Invalid timing at cue '+str(i))
            actual.append((c['passage'],ud.normalize('NFC',w)))
            prev=t
        limit = p['cues'][i+1]['starts'][0] if i+1<len(p['cues']) else duration
        c['end']=c.get('end',limit)
        require(prev+1/FPS<=c['end']<=limit, 'Caption runs beyond the audio or overlaps')
    for n,(w,v) in enumerate(zip(expected,actual)):
        require(w==v, f'Arabic or order mismatch at word {n+1}, passage {refs[w[0]]["ref"]}')
    require(len(expected)==len(actual), 'Missing or extra Arabic words')
    if label(p.get('watermark') or '') in ('skip','none',''):
        p['watermark']=None
    for key in ['ar']+langs+(['mark'] if p['watermark'] else [])+['active']:
        require(re.fullmatch(r'#[0-9a-fA-F]{6}',p['colors'][key]), 'Invalid color '+key)
    rgb=lambda k:bytes.fromhex(p['colors'][k][1:])
    require(math.dist(rgb('ar'),rgb('active'))>=54,'Use a clearly visible highlight')


def transcript(text):
    # Comparison only. Never use this reduced form for display or source checks.
    return [''.join(c for c in ud.normalize('NFD', w)
                    if ud.category(c).startswith('L') and c != 'ـ').replace('ٱ','ا')
            for w in tokens(text)]


def check_listening(audio, p, refs, log):
    digest=hashlib.sha256()
    with audio.open('rb') as f:
        for part in iter(lambda:f.read(1<<20), b''):
            digest.update(part)
    require(log['sha256']==digest.hexdigest(), 'Listening notes belong to a different recording')
    require(len(log['segments'])==len(refs), 'Check every heard segment including repeats')
    for i, (r,a) in enumerate(zip(refs,log['segments'])):
        require(transcript(a['heard'])==transcript(r['text']),
                'Replay segment '+str(i+1)+' at '+str(a['start'])+'s. Words differ from '+r['ref'])
        first=next(c['starts'][0] for c in p['cues'] if c['passage']==i)
        require(a['start']>=0 and abs(first-a['start'])<=.35, 'Check start of segment '+str(i+1))
    require(p.get('rationale','').strip(),'Document why the design and fonts suit this recording')


def motion_test(scene, duration, ref):
    # Hold caption parameters constant, so changing text alone cannot pass.
    count=max(3, min(120, math.ceil(duration/2)))
    previous=None
    frozen=0
    scores=[]
    for n in range(count+1):
        t=duration*(n+.07)/(count+1)
        frame=scene['frame'](t,duration,ref,.5)
        require(frame.size==FRAME and frame.mode=='RGB','Check scene size and color space')
        current=frame.resize((135,240),Image.Resampling.BOX)
        if previous is not None:
            diff=ImageChops.difference(current,previous).convert('L').histogram()
            score=sum(diff[3:])/sum(diff)
            scores.append(score)
            frozen=frozen+1 if score<.002 else 0
            require(frozen<3,'Scene appears frozen near '+str(round(t,2))+'s')
        previous=current
    require(sum(scores)/len(scores)>.01, 'Scene motion too limited. Check independent depth layers')
    print('Motion samples',len(scores),'Mean changed fraction',round(sum(scores)/len(scores),4))


def fingerprints(p, history):
    # Skip the creator's handle and captions. Store only local design fingerprints.
    scene=ast.dump(ast.parse(read('scene.py')),include_attributes=False)
    keys=['ar']+p['languages']
    pieces={'scene':scene, 'colors':sorted(p['colors'][k].lower() for k in keys+['active']),
            'placement':[p['positions'][k] for k in keys],
            'typefaces':[(Path(p['fonts'][k]).name,p['size'][k]) for k in keys]}
    result={key:hashlib.sha256(json.dumps(value).encode()).hexdigest() for key,value in pieces.items()}
    for old in history:
        if old['id']!=p['id']:
            for k,v in result.items():
                require(v!=old.get('fingerprints',{}).get(k),'Reused '+k+' in a new project')
    return result


def duration_of(path):
    args=['ffprobe','-v','error','-select_streams','a:0','-show_entries','stream=duration','-of','csv=p=0',str(path)]
    raw=sp.check_output(args,text=True).strip().splitlines()
    require(raw,'No audio track')
    if raw[0] not in ('N/A',''):
        return float(raw[0])
    audio=sp.check_output(['ffmpeg','-v','error','-i',str(path),'-map','0:a:0','-ar','8000','-ac','1','-f','s16le','-'])
    return len(audio)/16000


def layer(p,key,rows):
    # Each Arabic token is a whole shaping unit, including all its marks.
    is_ar=key=='ar'
    text=' '.join(w for row in rows for w in row)
    face=p['fonts'][key]
    with TTFont(face,fontNumber=0) as f:
        cmap=f.getBestCmap()
        missing={hex(ord(c)) for c in text if ord(c) not in cmap and not c.isspace() and c not in '\u200c\u200d'}
        require(not missing,'Missing glyphs for '+key+' '+str(missing))
    rtl=is_ar or p.get('directions',{}).get(key, 'rtl' if any(ud.bidirectional(c) in ('AL','R') for c in text) else 'ltr')=='rtl'
    direction='rtl' if rtl else 'ltr'
    cx,cy=p['positions'][key]
    maxw=2*min(cx-70,1010-cx)
    minimum=62 if is_ar else 26 if key=='mark' else 36
    for size in range(p['size'][key],minimum-1,-1):
        f=ImageFont.truetype(face,size)
        boxes=[[f.getbbox(w,direction=direction,anchor='ls') for w in row] for row in rows]
        widths=[sum(b[2]-b[0] for b in line)+round(size*.27)*(len(line)-1) for line in boxes]
        if max(widths)<=maxw:
            break
    else:
        raise ValueError('Split the phrase or adjust margins for '+key)
    heights=[max(b[3] for b in line)-min(b[1] for b in line) for line in boxes]
    gap=round(size*.25)
    height=sum(heights)+gap*(len(heights)-1)
    width=max(widths)
    surface=Image.new('RGBA',(width+8,height+8))
    draw=ImageDraw.Draw(surface)
    order=[]
    top=4
    for row,bb,ww,hh in zip(rows,boxes,widths,heights):
        x=4+(width-ww)//2+(ww if rtl else 0)
        baseline=top-min(b[1] for b in bb)
        for word,b in zip(row,bb):
            width_word=b[2]-b[0]
            if rtl:
                x-=width_word
            draw.text((x-b[0],baseline),word,font=f,anchor='ls',direction=direction,fill=p['colors'][key])
            order.append((x,top,x+width_word,top+hh))
            x+=-round(size*.27) if rtl else width_word+round(size*.27)
        top+=hh+gap
    return surface,order,(cx-surface.width//2,cy-surface.height//2)


def sections(p,c):
    words=c['words']
    rows=[words[:c['lines'][0]]]
    if len(c['lines'])==2:
        rows.append(words[c['lines'][0]:])
    groups={'ar':layer(p,'ar',rows)}
    for key in p['languages']:
        groups[key]=layer(p,key,[[line] for line in c['meanings'][key]])
    if p['watermark']:
        groups['mark']=layer(p,'mark',[[p['watermark']]])
    return groups


def compose(p,scene,c,ref,groups,t,duration,active):
    age=t-c['starts'][0]
    left=c['end']-t
    background=scene['frame'](t,duration,ref,max(0,min(1,age/(age+left))))
    require(background.size==FRAME and background.mode=='RGB','Scene must be 1080x1920 RGB')
    canvas=background.copy()
    occupied=[]
    for key,(im,boxes,(x,y)) in groups.items():
        if key!='mark':
            if age<0 or left<=0:
                continue
            dx,dy,opacity=scene['transition'](t,age,left,key)
            require(0<=opacity<=1,'Opacity must be within 0..1')
            x+=round(dx)
            y+=round(dy)
        else:
            opacity=.8
        r,b=x+im.width,y+im.height
        require(x>=60 and y>=90 and r<=1020 and b<=1640,'Move '+key+' into the title-safe area')
        for X,Y,R,B in occupied:
            require(r+8<=X or x>=R+8 or b+8<=Y or y>=B+8,'Separate caption layers near '+str(t))
        occupied.append((x,y,r,b))
        plane=im.copy()
        if key=='ar':
            box=boxes[active]
            patch=plane.crop(box)
            accent=Image.new('RGBA',patch.size,p['colors']['active'])
            accent.putalpha(patch.getchannel('A'))
            plane.paste(accent,box)
        alpha=plane.getchannel('A')
        if opacity!=1:
            alpha=alpha.point(lambda v:round(v*opacity))
        canvas.paste(plane,(x,y),alpha)
    return canvas


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--audio',required=True,type=Path)
    cli.add_argument('--out',type=Path,default=Path('final.mp4'))
    cli.add_argument('--history',required=True,type=Path)
    cli.add_argument('--preview',action='store_true')
    args=cli.parse_args()
    require(features.check('raqm'),'Install Pillow with RAQM support')
    duration=duration_of(args.audio.resolve())
    p=json.loads(read('project.json'))
    refs=json.loads(read('source.json'))
    hist=json.loads(read(args.history)) if args.history.exists() else []
    validate(p,refs,hist,duration)
    check_listening(args.audio.resolve(),p,refs,json.loads(read('listening.json')))
    prints=fingerprints(p,hist)
    scene=runpy.run_path('scene.py')
    motion_test(scene,duration,refs[0]['ref'])
    folder=Path('proofs')
    folder.mkdir(exist_ok=True)
    cues=p['cues']
    times=[]
    for i,c in enumerate(cues):
        t=(c['starts'][0]+c['end'])/2
        times.append(t)
        active=sum(s<=t for s in c['starts'])-1
        img=compose(p,scene,c,refs[c['passage']]['ref'],sections(p,c),t,duration,active)
        img.save(folder/f'proof-{i:04}.png')
        for j,start in enumerate(c['starts']):
            end=c['starts'][j+1] if j+1<len(c['starts']) else c['end']
            probe=(start+end)/2
            ph=compose(p,scene,c,refs[c['passage']]['ref'],sections(p,c),probe,duration,j)
            ph.resize((360,640),Image.Resampling.LANCZOS).save(folder/f'word-{i:04}-{j:03}.png')
    print('Proofs',len(cues),'Words',sum(len(c['words']) for c in cues),'Seconds',duration,flush=True)
    if args.preview:
        return
    out=args.out.resolve()
    require(args.history.resolve() not in {out,args.audio.resolve(),Path('project.json').resolve(),Path('source.json').resolve(),Path('scene.py').resolve(),Path('listening.json').resolve()},'Use a separate history file')
    require(out.suffix.lower()=='.mp4' and not out.exists(),'Choose a new .mp4 output path')
    args_ff=['ffmpeg','-v','error','-n','-f','rawvideo','-pix_fmt','rgb24','-s','1080x1920','-r',str(FPS),
             '-i','pipe:0','-i',str(args.audio.resolve()),'-map','0:v:0','-map','1:a:0','-map_metadata','-1',
             '-c:v','libx264','-preset','veryfast','-crf','16','-threads','5','-pix_fmt','yuv420p',
             '-c:a','aac','-b:a','256k','-movflags','+faststart',str(out)]
    i=-1
    with sp.Popen(args_ff,stdin=sp.PIPE) as pipe:
        try:
            for n in range(math.ceil(duration*FPS)):
                t=n/FPS
                if i<0 or i+1<len(cues) and t>=cues[i+1]['starts'][0]:
                    i+=1
                    c=cues[i]
                    groups=sections(p,c)
                    ref=refs[c['passage']]['ref']
                active=sum(s<=t for s in c['starts'])-1
                pipe.stdin.write(compose(p,scene,c,ref,groups,t,duration,active).tobytes())
        finally:
            pipe.stdin.close()
    require(pipe.returncode==0,'Encoding failed')
    require(abs(duration_of(out)-duration)<.10,'Check audio length')
    sp.run(['ffmpeg','-v','error','-xerror','-i',str(out),'-f','null','-'],check=True)
    for i,t in enumerate(times):
        sp.run(['ffmpeg','-v','error','-y','-ss',str(t),'-i',str(out),'-frames:v','1',str(folder/f'decoded-{i:04}.png')],check=True)
    # Inspect a decoded frame during each spoken word. Keep thumbnails local.
    wanted=set()
    for c in cues:
        for j,start in enumerate(c['starts']):
            end=c['starts'][j+1] if j+1<len(c['starts']) else c['end']
            wanted.add(math.ceil(start*FPS) if (end-start)*FPS<2 else round((start+end)*FPS/2))
    expr='+'.join('eq(n'+chr(92)+','+str(n)+')' for n in sorted(wanted))
    sp.run(['ffmpeg','-v','error','-y','-i',str(out),'-an','-vf',
            'select='+expr+',scale=360:640','-fps_mode','passthrough',
            str(folder/'review-%05d.png')],check=True)
    hist=[x for x in hist if x['id']!=p['id']]
    hist.append({'id':p['id'],'design':p['design'],'fingerprints':prints})
    args.history.parent.mkdir(parents=True,exist_ok=True)
    args.history.write_text(json.dumps(hist,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Inspect decoded frames and listen before release.',out)


if __name__=='__main__':
    main()
