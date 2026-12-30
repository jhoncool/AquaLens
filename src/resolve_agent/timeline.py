"""Build small bounded requests for Resolve. No model text reaches the Lua channel."""
import json
import math
from pathlib import Path
import re

from resolve_pilot.lua_snippets.library import lua_string
import transport
from transport import execute

VERSIONS = {'A': 'AquaLens', 'B': 'Fusion', 'C': 'Warm details',
            'D': 'Auto edit', 'E': 'White balance and contrast',
            'F': 'Water reef and subject', 'Z': 'Relative depth', 'G': 'Revision 1', 'H': 'Revision 2'}


def active(row, version):
    return version not in ('Z','G','H') or version in row.get('passes',{})


def job(folder, version):
    spec = json.loads((folder/'job.json').read_text())
    if not (version in VERSIONS and re.fullmatch('[0-9a-f]{10}', spec['run'])
            and 1 <= len(spec['clips']) <= 60):
        raise ValueError('Unknown timeline')
    width, height = spec.get('size', [1920,1080])
    if not all(type(x) is int and 2 <= x <= 8192 and x%2 == 0 for x in (width,height)):
        raise ValueError('Invalid resolution')
    whole = spec.get('whole') is True
    total = 0
    for i, row in enumerate(spec['clips'], 1):
        n, mix = row['frames'], row['mix']
        if not (type(n) is int and 1 <= n <= (2_000_000 if whole else 450) and 1 <= len(row['samples']) <= 7
                and all(type(k) is int and 0 <= k < n for k in row['samples'])):
            raise ValueError('Invalid clip')
        points = row.get('control',[])
        threshold = row.get('profile',{}).get('threshold',-.025)
        if type(threshold) not in (int,float) or not -.15<=threshold<=.065:
            raise ValueError('Invalid water key')
        if (not isinstance(points,list) or len(points)>12
                or any(type(k) is not int or not 0<=k<n for k in points)
                or points != sorted(set(points))):
            raise ValueError('Invalid control frames')
        for key, powers in row.get('passes',{}).items():
            if key not in ('F','Z','G','H') or not (isinstance(powers,list) and len(powers)==5
                    and all(type(v) in (int,float) and -1 <= v <= 1 for v in powers)):
                raise ValueError('Invalid layer strength')
        use = row.get('useDepth',[])
        passes = row.get('passes',{})
        if (not isinstance(use,list) or len(use)>3
                or any(k not in ('Z','G','H') or k not in passes for k in use)
                or ('Z' in passes)!=('Z' in use) or bool(use)!=bool(row.get('depth'))
                or (use and ('Z' not in use or row.get('keepBase') or passes['Z']!=passes.get('F')))):
            raise ValueError('Invalid depth variant')
        if mix is not None and not (len(mix) == 3 and all(
                type(x) in (float, int) and math.isfinite(x) and lo <= x <= hi
                for x, (lo, hi) in zip(mix, ((-.1,.1),(0,.2),(1.,1.4))))):
            raise ValueError('Invalid mixer')
        cdl = row.get('cdl')
        if not (isinstance(cdl, list) and len(cdl) == 5 and all(
                type(x) in (float, int) and math.isfinite(x) and lo <= x <= hi
                for x, (lo, hi) in zip(cdl, [(0.9,1.25)]*3 + [(-.14,0.), (1.,1.08)]))):
            raise ValueError('Invalid colour correction')
        for layer in ('base', 'raw', 'subject', 'refined', 'depth'):
            if layer in ('subject','refined','depth') and not row.get(layer):
                continue
            path = folder/'media'/f"{spec['run']}-{i:03}-{layer}.mov"
            if path.is_symlink() or not path.is_file() or path.resolve().parent != folder/'media':
                raise ValueError('Missing media')
        total += n
    if total > (2_000_000 if whole else 5400):
        raise ValueError('Film too long')
    return spec


def prelude(folder, spec, version):
    name = spec['run']+' - '+VERSIONS[version]
    total = sum(c['frames'] for c in spec['clips'] if active(c,version))
    width,height = spec.get('size',[1920,1080])
    return ('local dir='+lua_string(str(folder)+'/')+'\nlocal run='+lua_string(spec['run'])+
            '\nlocal name='+lua_string(name)+f'\nlocal width,height={width},{height}\nlocal total='+str(total)+"""
local function lookup()
    for i=1,p:GetTimelineCount() do
        local t=p:GetTimelineByIndex(i)
        if t:GetName()==name then
            assert(t:GetEndFrame()-t:GetStartFrame()==total,"changed duration")
            return t
        end
    end
end
local function selectTimeline()
    assert(not p:IsRenderingInProgress(),"busy")
    local t=assert(lookup(),"missing timeline")
    if p:GetCurrentTimeline():GetName()~=name then assert(p:SetCurrentTimeline(t)) end
    return t
end
""")


def assemble(folder, version):
    spec = job(folder, version)
    clips = spec['clips']
    choices = [version]*len(clips)
    if version == 'D':
        choices = json.loads((folder/'choices.json').read_text())['choices']
    if len(choices) != len(clips) or any(k not in ('A', 'B', 'C', 'E','F','Z','G','H') for k in choices):
        raise ValueError('Invalid selection')
    rows = []
    for i,(row, key) in enumerate(zip(clips, choices),1):
        if not active(row,version):
            continue
        powers = row.get('passes',{}).get(key)
        if version=='D' and ((key in ('F','Z','G','H') and not powers)
                            or (row.get('keepBase') and key!='A')):
            raise ValueError('No approved correction for this shot')
        if key=='F' and not powers:
            key = 'A'
        matte = 'refined' if key in row.get('useRefined',[]) else 'subject'
        if not powers or not row.get(matte):
            matte = ''
        mix = row['mix']
        if not mix and key in ('B','C'):
            key = 'A'
        threshold = row.get('profile',{}).get('threshold',-.025)
        depth = 'depth' if key in row.get('useDepth',[]) else ''
        rows.append(('{%d,"%s",'+','.join(['%.5f']*8)+',%d,"%s",'+','.join(['%.5f']*6)+',"%s"}') %
                    (row['frames'],key,*(mix or [0,0,1]),*row['cdl'],i,matte,*(powers or [0]*5),threshold,depth))
    if not rows:
        raise ValueError('Empty correction')
    script = '\n'.join(Path(__file__).with_name(file).read_text()
                       for file in ('mixer.lua','assemble.lua'))
    return execute(prelude(folder,spec,version)+'local cuts={'+','.join(rows)+'}\n'+script,
                   280, timeline_change=True)


def proofs(folder, version, *, motion=False):
    spec = job(folder, version)
    offset = 0
    requests = []
    for i, row in enumerate(spec['clips']):
        if not active(row,version):
            continue
        points = row['samples']
        if motion:
            points = row['control'] if row.get('checking')==version else []
        for j, shot in enumerate(points):
            prefix = 'motion-' if motion else ''
            path = folder/'proof'/f'{prefix}{version}-{i}-{j}.png'
            if not path.exists():
                requests.append('{%d,%s}' % (offset+shot, lua_string(path.name)))
        offset += row['frames']
    done = 0
    for start in range(0, len(requests), 12):
        batch = requests[start:start+12]
        result = execute(prelude(folder,spec,version)+'local samples={'+','.join(batch)+'}'+"""
local t=selectTimeline()
for _,entry in ipairs(samples) do
    local r=t:ExportFrame(entry[1],{outputType="file",filePath=dir.."proof/"..entry[2]})
    assert(r and (r==true or r.success),"proof failed "..entry[2])
end
return {count=#samples}
""", 220)
        done += result['count']
    return dict(version=version, exported=done)


def render(folder, version):
    spec = job(folder, version)
    marker = folder/f'{version}.job'
    if marker.exists() or (folder/f'{version}.mov').exists():
        raise FileExistsError('Render already requested')
    result = execute(prelude(folder,spec,version) + 'local key='+lua_string(version)+"""
local t=selectTimeline()
p:SetCurrentRenderMode(1)
assert(p:SetCurrentRenderFormatAndCodec("mov","ProRes422LT"),"codec")
local ok=p:SetRenderSettings({SelectAllFrames=true,TargetDir=dir,CustomName=key,
        ExportVideo=true,ExportAudio=true,FormatWidth=width,FormatHeight=height,
        FrameRate=30,AudioCodec="lpcm",AudioSampleRate=48000})
assert(ok,"render settings")
local id=assert(p:AddRenderJob(),"render job")
return {id=id,started=p:StartRendering({id},false),frames=total}
""")
    with marker.open('x') as f:
        json.dump(result, f)
    if not result.get('started'):
        raise RuntimeError('Render not started')
    return result


def status(folder, version):
    job(folder, version)
    request = json.loads((folder/f'{version}.job').read_text())
    return execute('return p:GetRenderJobStatus('+lua_string(request['id'])+')')


def save(folder):
    spec = job(folder, 'A')
    target = folder/(spec['run']+'.drp')
    if target.exists():
        raise FileExistsError('Project export already exists')
    return execute('assert(not p:IsRenderingInProgress());assert(pm:SaveProject());'
                   'return {saved=pm:ExportProject(p:GetName(),'+lua_string(str(target))+
                   ',true),project=p:GetName(),timelines=p:GetTimelineCount()}')


def release(folder):
    spec = job(folder,'D')
    project = transport.state()
    pid = transport.console._resolve_pid()
    if not pid or not project.get('id') or not transport.ready():
        raise RuntimeError('Cannot release active editor')
    result = execute(prelude(folder,spec,'D')+"""
assert(not p:IsRenderingInProgress(),"busy")
local t=assert(lookup(),"missing timeline")
assert(p:GetCurrentTimeline():GetName()==name,"changed timeline")
assert(pm:SaveProject(),"save")
return {saved=true,id=p:GetUniqueId(),idle=not p:IsRenderingInProgress()}
""")
    if (result.get('id')!=project['id'] or not result.get('saved') or not result.get('idle')
            or pid!=transport.console._resolve_pid() or not transport.ready()):
        raise RuntimeError('Workspace changed')
    return dict(pid=pid)
