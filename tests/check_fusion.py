"""Evaluate AquaLens's CustomTool equations in Resolve's bundled LuaJIT.

This offline parity test does not open the editor or connect to a project.
It checks the generated math. A real Resolve export is a separate test.
"""
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]/'src'
sys.path.insert(0,str(ROOT))
from resolve_agent.offline import fusion
from resolve_agent.water import apply

FUSCRIPT = Path('/Applications/DaVinci Resolve/DaVinci Resolve.app/'
                 'Contents/Libraries/Fusion/fuscript')
COEFFICIENTS = [(-.065,.012,1.02),(.081,.175,1.355),(.04813,.069,1.10125)]
SIZE = 17
STRENGTHS = [(.42,.21,.45,0,0,-.10),(-.13,.52,.67,.24,.32,.064),
             (.65,-.25,-.27,-.33,-.14,.021)]

# The strings are generated only by the local Lua file, with fixed test constants.
# Use the CustomTool names for the input channels and intermediate equations.
CHECK = """
local min,max=math.min,math.max
local out=assert(io.open("channels.txt","w"))
for _,c in ipairs(cuts) do
    local mix={}
    setChannels(mix,c)
    local script="local min,max=math.min,math.max\\nreturn function(r1,g1,b1)\\n"
    for j=1,4 do
        script=script.."local i"..j.."="..mix["Intermediate"..j].."\\n"
    end
    script=script.."return "..table.concat({mix.RedExpression,mix.GreenExpression,
        mix.BlueExpression,mix.AlphaExpression},",").."\\nend"
    local evaluate=assert(loadstring(script))()
    for r=0,n do for g=0,n do for b=0,n do
        local red,green,blue,alpha=evaluate(r/n,g/n,b/n)
        out:write(string.format("%.9f %.9f %.9f %.9f\\n",red,green,blue,alpha))
    end end end
end
out:close()
"""

SEPARATED = """
local function graph(c,hero)
    local nodes={}
    local comp={}
    function comp:FindToolByID()
        return {Input={GetConnectedOutput=function() return 1 end}}
    end
    function comp:AddTool(name)
        assert(name=="Custom")
        local tool={SetAttrs=function()end,Output=#nodes+2}
        table.insert(nodes,tool)
        return tool
    end
    corrections({AddFusionComp=function() return comp end},c,hero)
    local script="local min,max=math.min,math.max\\nreturn function(r1,g1,b1,a1)\\n"
    for idx,node in ipairs(nodes) do
        assert(node.Image1==idx)
        for k=1,4 do
            script=script.."local i"..k.."="..node["Intermediate"..k].."\\n"
        end
        script=script.."r1,g1,b1,a1="..table.concat({node.RedExpression,node.GreenExpression,
                node.BlueExpression,node.AlphaExpression},",").."\\n"
    end
    return assert(loadstring(script.."return r1,g1,b1,a1\\nend"))()
end
local out=assert(io.open("layers.txt","w"))
for _,values in ipairs(sets) do
    local cut={}
    for k,v in ipairs(values) do cut[12+k]=v end
    local bg=graph(cut,false)
    local fg=graph(cut,true)
    local plate=graph(cut,"depth")
    for _,d in ipairs({0,.17,.35}) do for _,a in ipairs({0,.25,.5,.9,1}) do
        for r=0,n do for g=0,n do for b=0,n do
            local R,G,B=bg(r/n,g/n,b/n,1)
            local u,v,w,coverage=plate(d*r/n,d*g/n,d*b/n,d)
            assert(coverage==d)
            R,G,B=u+(1-d)*R,v+(1-d)*G,w+(1-d)*B
            local x,y,z,alpha=fg(a*r/n,a*g/n,a*b/n,a)
            assert(alpha==a)
            out:write(string.format("%.9f %.9f %.9f\\n",x+(1-a)*R,y+(1-a)*G,z+(1-a)*B))
        end end end
    end end
end
out:close()
"""


def check(interpreter):
    steps = np.linspace(0.,1.,SIZE,dtype=np.float32)
    pixels = np.stack(np.meshgrid(steps,steps,steps,indexing='ij'),axis=-1).reshape(-1,3)
    rows,expected = [],[]
    for coefficients in COEFFICIENTS:
        full,layer,alpha = fusion(pixels,coefficients)
        expected += [np.column_stack((full,np.ones_like(alpha))),
                     np.column_stack((layer*alpha,alpha))]
        for k in 'BC':
            rows.append('{90,"%s",%.5f,%.5f,%.5f}' % (k,*coefficients))
    lua = ROOT/'resolve_agent'
    mixer = (lua/'mixer.lua').read_text()
    assembly = (lua/'assemble.lua').read_text()
    script = (mixer+'\nlocal function compileOnly()\n'+assembly+'\nend\n'
              +'local cuts={'+','.join(rows)+'}\nlocal n='+str(SIZE-1)+'\n'+CHECK)
    sets = ['{'+','.join(str(v) for v in params)+'}' for params in STRENGTHS]
    script += '\nlocal sets={'+','.join(sets)+'}\n'+SEPARATED
    with tempfile.TemporaryDirectory(prefix='aqualens-lua-') as directory:
        path = Path(directory)/'check.lua'
        path.write_text(script)
        subprocess.run([interpreter,'-l','lua',path],check=True,cwd=directory,timeout=60)
        actual = np.loadtxt(path.with_name('channels.txt'))
        separated = np.loadtxt(path.with_name('layers.txt'))
    target = np.vstack(expected)
    np.testing.assert_allclose(actual,target,rtol=0.,atol=2e-6)
    print(f'Fusion equations · {len(actual)} RGBA pairs · '
          f'max error {np.max(np.abs(actual-target)):.3g}')
    expected = np.vstack([apply(pixels,values[:5],values[5],np.full(len(pixels),alpha),
                                np.full(len(pixels),depth))
                          for values in STRENGTHS for depth in (0,.17,.35) for alpha in (0,.25,.5,.9,1)])
    np.testing.assert_allclose(separated,expected,rtol=0.,atol=2e-6)
    print(f'Water, reef, hero, 3 depth and 5 alpha levels · {len(expected)} combinations · '
          f'max error {np.max(np.abs(separated-expected)):.3g}')


if __name__ == '__main__':
    check(Path(sys.argv[1]) if len(sys.argv)>1 else FUSCRIPT)
