-- Inputs are pre-trimmed, aligned ProRes from AquaLens with a single PCM bed on V1.
-- Corrections are separate editable nodes. Only V1 carries audio.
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
end
assert(pool:SetCurrentFolder(bin))
local byName={}
for _,v in ipairs(bin:GetClipList()) do byName[v:GetName()]=v end
local paths={}
local depth,depthEffects={},{}
local upperTrack=2
for _,c in ipairs(cuts) do
    if c[19]~="" then upperTrack=3 end
    for _,layer in ipairs({"base","raw",c[12],c[19]}) do
        if layer~="" and not byName[file(c[11],layer)] then
            paths[#paths+1]=dir.."media/"..file(c[11],layer)
        end
    end
end
if #paths>0 then
    local imported=pool:ImportMedia(paths)
    assert(imported and #imported==#paths,"import")
    for _,v in ipairs(imported) do byName[v:GetName()]=v end
end
local lower,upper,effects={},{},{}
for i,c in ipairs(cuts) do
    lower[i]={mediaPoolItem=assert(byName[file(c[11],"base")]),startFrame=0,endFrame=c[1]}
end
local t=assert(pool:CreateTimelineFromClips(name,lower),"base timeline")
if p:GetCurrentTimeline():GetName()~=name then assert(p:SetCurrentTimeline(t)) end
if width~=1920 or height~=1080 then
    t:SetSetting("useCustomSettings","1")
    t:SetSetting("timelineResolutionWidth",tostring(width))
    t:SetSetting("timelineResolutionHeight",tostring(height))
    assert(tonumber(t:GetSetting("timelineResolutionWidth"))==width and
           tonumber(t:GetSetting("timelineResolutionHeight"))==height,"unsupported source size")
end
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
    elseif separated(c) then
        corrections(original[i],c,false)
    end
    if c[19]~="" then
        local media=assert(byName[file(c[11],c[19])])
        media:SetClipProperty("Alpha mode","Straight")
        depth[#depth+1]={mediaPoolItem=media,startFrame=0,endFrame=c[1],
                         mediaType=1,trackIndex=2,recordFrame=cursor}
        depthEffects[#depthEffects+1]=c
    end
    if c[2]=="B" or c[2]=="C" or c[12]~="" then
        local layer=c[12]~="" and c[12] or "raw"
        local media=assert(byName[file(c[11],layer)])
        if c[12]~="" then media:SetClipProperty("Alpha mode","Straight") end
        upper[#upper+1]={mediaPoolItem=media,startFrame=0,
                        endFrame=c[1],mediaType=1,trackIndex=upperTrack,recordFrame=cursor}
        effects[#effects+1]=c
    end
    cursor=cursor+c[1]
end
t:SetTrackName("video",1,"AquaLens")
local function overlay(items,effects,track,label,isDepth)
    if #items==0 then return end
    assert(t:AddTrack("video"),"new video layer")
    t:SetTrackName("video",track,label)
    local added=pool:AppendToTimeline(items)
    assert(added and #added==#items,"added clips")
    local clips=t:GetItemListInTrack("video",track)
    assert(#clips==#items,"overlay count")
    for i,v in ipairs(clips) do
        local c=effects[i]
        assert(v:GetStart()==items[i].recordFrame and v:GetDuration()==c[1],"overlay sync")
        assert(v:GetName()==items[i].mediaPoolItem:GetName(),"overlay source")
        if isDepth then
            corrections(v,c,"depth")
        elseif separated(c) then
            corrections(v,c,true)
        else
            local comp=assert(v:AddFusionComp(),"comp")
            local out=assert(comp:FindToolByID("MediaOut"))
            local input=assert(out.Input:GetConnectedOutput())
            local mix=assert(comp:AddTool("Custom"))
            mix:SetAttrs({TOOLS_Name=c[2]=="B" and "OpenWaterRGB" or "WarmDetailRGB"})
            mix.Image1=input
            setChannels(mix,c)
            out.Input=mix.Output
        end
    end
end
overlay(depth,depthEffects,2,"Fusion - Relative depth",true)
overlay(upper,effects,upperTrack,"Fusion - Subject / RGB",false)
assert(t:GetEndFrame()==cursor,"end mismatch")
assert(pm:SaveProject(),"save")
return {name=name,frames=cursor-start,shots=#original,overlays=#upper,depth=#depth,audio=t:GetTrackCount("audio")}
