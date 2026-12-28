-- Inputs are pre-trimmed, aligned ProRes from AquaLens with a single PCM bed on V1.
-- Only the extra video layer is processed in Fusion. Switch recipes at cuts.
assert(not p:IsRenderingInProgress(), "busy")
if p:GetTimelineCount()==0 then
    p:SetSetting("timelineFrameRate","30")
    p:SetSetting("timelineResolutionWidth","1920")
    p:SetSetting("timelineResolutionHeight","1080")
end
assert(tonumber(p:GetSetting("timelineFrameRate"))==30,"workspace fps")
assert(tonumber(p:GetSetting("timelineResolutionWidth"))==1920 and
       tonumber(p:GetSetting("timelineResolutionHeight"))==1080,"workspace size")
assert(not lookup(),"timeline already exists")
local pool=assert(p:GetMediaPool())
local root=pool:GetRootFolder()
local bin
for _,sub in ipairs(root:GetSubFolderList()) do
    if sub:GetName()==run then bin=sub end
end
local function file(i,layer)
    return string.format("%s-%03d-%s.mov",run,i,layer)
end
if not bin then
    bin=assert(pool:AddSubFolder(root,run),"bin")
    assert(pool:SetCurrentFolder(bin))
    local paths={}
    for i=1,#cuts do
        for _,layer in ipairs({"base","raw"}) do paths[#paths+1]=dir.."media/"..file(i,layer) end
    end
    local imported=pool:ImportMedia(paths)
    assert(imported and #imported==#paths,"import")
end
assert(pool:SetCurrentFolder(bin))
local byName={}
for _,v in ipairs(bin:GetClipList()) do byName[v:GetName()]=v end
local lower,upper,effects={},{},{}
for i,c in ipairs(cuts) do
    lower[i]={mediaPoolItem=assert(byName[file(i,"base")]),startFrame=0,endFrame=c[1]}
end
local t=assert(pool:CreateTimelineFromClips(name,lower),"base timeline")
if p:GetCurrentTimeline():GetName()~=name then assert(p:SetCurrentTimeline(t)) end
local start=t:GetStartFrame()
local cursor=start
local original=t:GetItemListInTrack("video",1)
assert(#original==#cuts,"wrong shot count")
for i,c in ipairs(cuts) do
    assert(original[i]:GetDuration()==c[1] and original[i]:GetStart()==cursor,"V1 sync")
    if c[2]=="E" then
        local cdl={NodeIndex=1,Slope=string.format("%.5f %.5f %.5f",c[6],c[7],c[8]),
                   Offset=string.format("%.5f %.5f %.5f",c[9],c[9],c[9]),Power="1 1 1",
                   Saturation=c[10]}
        assert(original[i]:SetCDL(cdl),"CDL")
    elseif c[2]~="A" then
        upper[#upper+1]={mediaPoolItem=assert(byName[file(i,"raw")]),startFrame=0,
                        endFrame=c[1],mediaType=1,trackIndex=2,recordFrame=cursor}
        effects[#effects+1]=c
    end
    cursor=cursor+c[1]
end
t:SetTrackName("video",1,"AquaLens")
if #upper>0 then
    assert(t:AddTrack("video"),"new video layer")
    t:SetTrackName("video",2,"Fusion - RGB")
    local added=pool:AppendToTimeline(upper)
    assert(added and #added==#upper,"added clips")
    local clips=t:GetItemListInTrack("video",2)
    assert(#clips==#upper,"V2 count")
    for i,v in ipairs(clips) do
        local c=effects[i]
        assert(v:GetStart()==upper[i].recordFrame and v:GetDuration()==c[1],"V2 sync")
        assert(v:GetName()==upper[i].mediaPoolItem:GetName(),"V2 source")
        local comp=assert(v:AddFusionComp(),"comp")
        local out=assert(comp:FindToolByID("MediaOut"))
        local input=assert(out.Input:GetConnectedOutput())
        local mix=assert(comp:AddTool("Custom"))
        mix:SetAttrs({TOOLS_Name=c[2]=="B" and "OpenWaterRGB" or "WarmDetailRGB"})
        mix.Image1=input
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
            mix.Intermediate4="0.80*i3*i3*(3-2*i3)*min(1,max(0,(g1-0.09)*7))*min(1,max(0,(0.94-g1)*7))*min(1,max(0,(0.28-r1)*9))"
            mix.RedExpression="i4*("..red.."+min(0.063,0.28*max(0,0-i1))*min(1,(1-"..red..")*5))"
            mix.GreenExpression="i4*max(0,"..green.."-min(0.025,0.12*max(0,0-i1)))"
        end
        mix.BlueExpression="i4*min(1,max(0,0.94*i2+1.49*i1+0.031))"
        mix.AlphaExpression="i4"
        out.Input=mix.Output
    end
end
assert(t:GetEndFrame()==cursor,"end mismatch")
assert(pm:SaveProject(),"save")
return {name=name,frames=cursor-start,shots=#original,overlays=#upper,audio=t:GetTrackCount("audio")}
