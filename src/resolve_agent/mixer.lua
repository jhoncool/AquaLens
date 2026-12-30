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

-- The hero is always above the optional depth plate. Fusion works premultiplied.
local function separated(c)
    return c[2]=="F" or c[2]=="Z" or c[2]=="G" or c[2]=="H"
end
local function corrections(item,c,hero)
    local comp=assert(item:AddFusionComp(),"layer comp")
    local out=assert(comp:FindToolByID("MediaOut"))
    local input=assert(out.Input:GetConnectedOutput())
    local function node(name,weight,r,g,b)
        local tool=assert(comp:AddTool("Custom"))
        tool:SetAttrs({TOOLS_Name=name})
        tool.Image1=input
        tool.Intermediate1="(0.2126*r1+0.7152*g1+0.0722*b1)/max(0.0001,a1)"
        -- Avoid extreme values on a partially covered edge or silver highlights.
        tool.Intermediate2="min(1,max(0,(i1-0.06)*6))*min(1,max(0,(0.93-i1)*6))"
        tool.Intermediate3=string.format("min(1,max(0,(b1-r1-0.055)*5))*min(1,max(0,(g1-r1-0.022)*7))*min(1,max(0,(b1-g1-(%.5f))*12))",c[18])
        tool.Intermediate4="i2*("..weight..")"
        local function channel(source,delta)
            return "min(a1,max(0,"..source.."+i4*("..delta..")))"
        end
        tool.RedExpression=channel("r1",r)
        tool.GreenExpression=channel("g1",g)
        tool.BlueExpression=channel("b1",b)
        tool.AlphaExpression="a1"
        input=tool.Output
    end
    if hero=="depth" then
        -- Only warmed near surfaces have alpha. Offset the red reduction
        -- in G and B to keep luminance stable even as an object approaches.
        node("RelativeDepth","1","-0.12*g1","0.030*g1","0.055*g1")
    elseif hero then
        local function pigment(ch) return "0.24*("..ch.."-i1*a1)+0.055*(i1-0.40)*a1" end
        node("Hero",string.format("%.5f",c[15]),pigment("r1"),pigment("g1"),pigment("b1"))
    else
        node("OpenWater",string.format("i3*(%.5f)",c[13]),"-0.022","-0.009","0.096")
        node("Reef",string.format("(1-i3)*min(1,max(0,(g1-b1+0.045)*7))*min(1,max(0,(g1-r1+0.04)*5))*min(1,max(0,(max(r1,max(g1,b1))-min(r1,min(g1,b1))-0.047)*9))*(%.5f)",c[14]),
             "0.14*(1-r1)","-0.022*g1","-0.044*b1")
    end
    if c[16]~=0 or c[17]~=0 then
        local light=string.format("a1*((%.5f)*0.070+(%.5f)*0.28*(i1-0.43))",c[16],c[17])
        node("Midtones","1",light,light,light)
    end
    out.Input=input
end
