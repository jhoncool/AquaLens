"""Set a single water key for the shot from smooth, chromatic midtones."""
import numpy as np

from .review import LUMA


def profile(rgb, habitat=None):
    """Measure the base that Fusion actually receives. No per-frame auto white balance."""
    rgb = np.asarray(rgb,dtype=np.float32)/255.
    r,g,b = np.moveaxis(rgb,-1,0)
    y = rgb @ LUMA
    # Texture is evidence against open water. Reject dark noise, near-neutral
    # sand, lamps, bright scales and the date area before estimating its hue.
    dx = np.abs(np.diff(y,axis=-1,prepend=y[...,:1]))
    dy = np.abs(np.diff(y,axis=-2,prepend=y[...,:1,:]))
    valid = (y>.11)&(y<.84)&(b<.975)&(g<.975)
    smooth = (dx+dy)<.022
    sea = valid & (b>r+.095) & (g>r+.048) & (b>g-.135) & smooth
    coverage = float(sea.mean())
    anchor = float(np.median((b-g)[sea])) if coverage>=.035 else 0.
    # Lower threshold on green-water shots, without treating olive coral as water.
    key = float(np.clip(anchor-.083,-.15,.065)) if coverage>=.035 else -.025
    reef = valid & (~smooth | (g>b+.018)) & (b-g<key+.045)
    support = float(((r>.045)&(r<.85))[reef].mean()) if np.count_nonzero(reef)>=64 else 0.
    light = (y>.78)&(np.ptp(rgb,axis=-1)<.16)
    dark = float((y<.17).mean())
    lamp = dark>.16 and light.mean()>.002 and np.percentile(y,65)<.43
    if habitat=='wreck':
        name = 'wreck'
    elif lamp:
        name = 'lamp'
    elif dark>.65:
        name = 'lowLight'
    elif coverage>=.08 and anchor<-.022:
        name = 'green'
    elif coverage>=.22 and anchor>.115:
        name = 'blue'
    elif coverage>=.40 and reef.mean()<.09:
        name = 'cyan'
    else:
        name = 'reef'
    water = {'green':.56,'blue':.11,'cyan':.43,'reef':.30,'lamp':.14,'lowLight':.11,'wreck':.18}[name]
    # A missing red channel has no recoverable texture. Never rely on red gain alone.
    coral = .25+.55*support
    if name in ('blue','lowLight','lamp'):
        coral *= .52
    if name=='wreck':
        coral = 0.
    if coverage<.035:
        water *= .4
    return dict(name=name,coverage=round(coverage,4),anchor=round(anchor,5),
                threshold=round(key,5),redSupport=round(support,4),lamp=bool(lamp),
                water=round(water,4),reef=round(coral,4))


def combine(raw,base):
    """Distinguish a missing camera channel from red already supplied by the base."""
    output = dict(base,sourceAnchor=raw['anchor'],redSupport=raw['redSupport'])
    name = raw['name']
    if raw['lamp'] or base['lamp']:
        name = 'lamp'
    elif name=='blue' and raw['coverage']<.40:
        name = 'reef'
    output['name'] = name
    if name=='blue':
        loss = raw['anchor']-base['anchor']
        # Restore some separation in pale water, leave deep saturated blues alone.
        output['water'] = round(float(np.clip(.19+1.65*loss,.12,.49)
                                * np.clip((.34-base['anchor'])/.16,.10,1)),4)
    elif name in ('cyan','green'):
        output['water'] = raw['water']
    elif name in ('lowLight','lamp','wreck'):
        output['water'] = .10
    output['reef'] = min(raw['reef'],base['reef'])
    if name=='lamp':
        output['reef'] *= .4
    output['reef'] = round(output['reef'],4)
    return output


def apply(rgb, powers, threshold, alpha=None, depth=None):
    """Local preview of the Fusion nodes. Matte remains at the same presentation time."""
    water,reef,subject,light,contrast = powers
    ramp = lambda x:np.clip(x,0.,1.)
    def add(image,layer,strength):
        r,g,b = np.moveaxis(image,-1,0)
        y = image @ LUMA
        gate = ramp((y-.06)*6)*ramp((.93-y)*6)
        key = ramp((b-r-.055)*5)*ramp((g-r-.022)*7)*ramp((b-g-threshold)*12)
        if layer=='water':
            weight = key
            delta = np.array([-.022,-.009,.096],np.float32)
        elif layer=='reef':
            weight = (1-key)*ramp((g-b+.045)*7)*ramp((g-r+.04)*5)*ramp((np.ptp(image,axis=-1)-.047)*9)
            delta = np.stack((.14*(1-r),-.022*g,-.044*b),axis=-1)
        elif layer=='hero':
            weight = 1.
            delta = .24*(image-y[...,None]) + .055*(y[...,None]-.40)
        elif layer=='depth':
            weight = 1.
            delta = g[...,None]*np.array([-.12,.030,.055],np.float32)
        else:
            weight = 1.
            delta = (.07*light+.28*contrast*(y-.43))[...,None]
        return ramp(image+(gate*weight*strength)[...,None]*delta)
    prior = add(add(rgb,'water',water),'reef',reef)
    prior = add(prior,'light',1.)
    if depth is not None:
        plate = add(add(rgb,'depth',1.),'light',1.)
        prior = prior+(plate-prior)*depth[...,None]
    if alpha is None:
        return prior
    fg = add(add(rgb,'hero',subject),'light',1.)
    return prior+(fg-prior)*alpha[...,None]
