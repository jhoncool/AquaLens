"""Build small bounded requests for Resolve. No model text reaches the Lua channel."""
import json
import math
from pathlib import Path
import re

from resolve_pilot.lua_snippets.library import lua_string
from transport import execute

VERSIONS = {'A': 'AquaLens', 'B': 'Fusion', 'C': 'Warm details',
            'D': 'Auto edit', 'E': 'White balance and contrast'}


def job(folder, version):
    spec = json.loads((folder/'job.json').read_text())
    if not (version in VERSIONS and re.fullmatch('[0-9a-f]{10}', spec['run'])
            and 1 <= len(spec['clips']) <= 60):
        raise ValueError('Unknown timeline')
    total = 0
    for i, row in enumerate(spec['clips'], 1):
        n, mix = row['frames'], row['mix']
        if not (type(n) is int and 1 <= n <= 450 and 1 <= len(row['samples']) <= 3
                and all(type(k) is int and 0 <= k < n for k in row['samples'])):
            raise ValueError('Invalid clip')
        if mix is not None and not (len(mix) == 3 and all(
                type(x) in (float, int) and math.isfinite(x) and lo <= x <= hi
                for x, (lo, hi) in zip(mix, ((-.1,.1),(0,.2),(1.,1.4))))):
            raise ValueError('Invalid mixer')
        cdl = row.get('cdl')
        if not (isinstance(cdl, list) and len(cdl) == 5 and all(
                type(x) in (float, int) and math.isfinite(x) and lo <= x <= hi
                for x, (lo, hi) in zip(cdl, [(0.9,1.25)]*3 + [(-.14,0.), (1.,1.08)]))):
            raise ValueError('Invalid colour correction')
        for layer in ('base', 'raw'):
            path = folder/'media'/f"{spec['run']}-{i:03}-{layer}.mov"
            if not path.is_file() or path.resolve().parent != folder/'media':
                raise ValueError('Missing media')
        total += n
    if total > 5400:
        raise ValueError('Film too long')
    return spec


def prelude(folder, spec, version):
    name = spec['run']+' - '+VERSIONS[version]
    total = sum(c['frames'] for c in spec['clips'])
    return ('local dir='+lua_string(str(folder)+'/')+'\nlocal run='+lua_string(spec['run'])+
            '\nlocal name='+lua_string(name)+'\nlocal total='+str(total)+"""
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
    if len(choices) != len(clips) or any(k not in ('A', 'B', 'C', 'E') for k in choices):
        raise ValueError('Invalid selection')
    rows = []
    for row, key in zip(clips, choices):
        mix = row['mix']
        if not mix and key in ('B','C'):
            key = 'A'
        rows.append('{%d,"%s",%.5f,%.5f,%.5f,%.5f,%.5f,%.5f,%.5f,%.5f}' %
                    (row['frames'],key,*(mix or [0,0,1]),*row['cdl']))
    script = '\n'.join(Path(__file__).with_name(file).read_text()
                       for file in ('mixer.lua','assemble.lua'))
    return execute(prelude(folder,spec,version)+'local cuts={'+','.join(rows)+'}\n'+script, 280)


def proofs(folder, version):
    spec = job(folder, version)
    offset = 0
    requests = []
    for i, row in enumerate(spec['clips']):
        for j, shot in enumerate(row['samples']):
            path = folder/'proof'/f'{version}-{i}-{j}.png'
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
        ExportVideo=true,ExportAudio=true,FormatWidth=1920,FormatHeight=1080,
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
