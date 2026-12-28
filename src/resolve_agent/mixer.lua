-- Fusion CustomTool expressions. Keep in sync with offline.fusion.
local function setChannels(mix,c)
    mix.Intermediate1=string.format("b1-g1-(%f)",c[3])
    mix.Intermediate2=string.format("(g1-%f)*%f",c[4],c[5])
    -- The key follows the colour difference, not a stationary rectangular box.
    -- Attenuate at both ends of the luminance range and where R is reliable.
    mix.Intermediate3="min(1,max(0,(-i1-0.025)*10.5))"
    local red="min(1,max(0,0.98*i2-2.35*max(0,i1)+0.88*max(0,0-i1)+0.27*r1))"
    local green="min(1,max(0,i2-0.24*max(0,i1)))"
    if c[2]=="B" then
        mix.Intermediate4="1"
        mix.RedExpression=red
        mix.GreenExpression=green
    else
        -- Retain some of the base colour even inside the key. Keep a
        -- warm flank distinct from a yellow fin and roll off near white.
        -- Reject cool outlines and pale reflected light even when the
        -- surrounding blue water raises the anchor for the whole shot.
        mix.Intermediate4="0.80*i3*i3*(3-2*i3)*min(1,max(0,(g1-0.09)*7))*min(1,max(0,(0.94-g1)*7))"..
          "*min(1,max(0,(0.28-r1)*9))*min(1,max(0,(g1-b1+0.008)*9))"..
          "*min(1,max(0,(0.49-b1)*6+max(0,g1-b1-0.07)*6))"
        mix.RedExpression="i4*("..red.."+min(0.063,0.28*max(0,0-i1))*min(1,(1-"..red..")*5))"
        mix.GreenExpression="i4*max(0,"..green.."-min(0.025,0.12*max(0,0-i1)))"
    end
    mix.BlueExpression="i4*min(1,max(0,0.94*i2+1.49*i1+0.031))"
    mix.AlphaExpression="i4"
end
