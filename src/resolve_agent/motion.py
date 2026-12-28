"""Conservative, per-shot stabilisation for the two layers of a pilot edit.

Estimate a camera path once from the original. A school moving past the
camera, a dark clip or motion in only one corner is not a reliable horizon.
The same bounded trajectory goes into both high-resolution source renders.
"""
import subprocess

import numpy as np

from analyze import root
from survey import cv2 as cv

WIDTH, HEIGHT = 640, 360
RATE = 30


def step(a, b):
    points = cv.goodFeaturesToTrack(a, 300, .017, 11, blockSize=5)
    if points is None or len(points) < 50:
        return None
    dest, status, error = cv.calcOpticalFlowPyrLK(a,b,points,None,winSize=(19,19),maxLevel=2)
    if dest is None or status is None or error is None:
        return None
    good = (status[:,0] > 0) & (error[:,0] < 16)
    source, target = points[good,0], dest[good,0]
    if len(source) < 45:
        return None
    center = np.array([WIDTH/2, HEIGHT/2])
    matrix, inliers = cv.estimateAffinePartial2D(source-center,target-center,
        method=cv.RANSAC,ransacReprojThreshold=1.5,maxIters=500)
    if matrix is None or inliers.mean() < .53:
        return None
    # Require actual agreement across the frame, not just many features
    # belonging to one moving subject.
    grid = {(int(x//160),int(y//120)) for x,y in source[inliers[:,0]==1]}
    if len(grid) < 6 or len({x for x,y in grid}) < 3:
        return None
    dx,dy = matrix[:,2]
    angle = np.arctan2(matrix[1,0],matrix[0,0])
    if abs(angle) > .045 or abs(dx) > 33 or abs(dy) > 24:
        return None
    return [dx,dy,angle]


def trajectory(steps, crop):
    valid = [i for i,item in enumerate(steps) if item is not None]
    if len(steps) < 44 or len(valid) < .88*len(steps):
        return None
    if max(np.diff([-1,*valid,len(steps)])) > 5:
        return None
    known = np.asarray([steps[i] for i in valid],float)
    if not np.isfinite(known).all() or np.any(np.abs(known) > [33,24,.045]):
        return None
    speed = np.stack([np.interp(np.arange(len(steps)),valid,col) for col in known.T],axis=1)
    # Preserve deliberate panning, even at the ends. Extrapolate the boundary
    # velocity before smoothing instead of assuming the camera stops at a cut.
    path = np.vstack([np.zeros(3),np.cumsum(speed,axis=0)])
    radius = 11
    def extend(edge, v, sign):
        return edge + sign*np.arange(1,radius+1)[:,None]*np.median(v,axis=0)
    padded = np.vstack([extend(path[0],speed[:6],-1)[::-1],
                        path,extend(path[-1],speed[-6:],1)])
    kernel = np.exp(-.5*(np.arange(-radius,radius+1)/3.8)**2)
    smooth = np.stack([np.convolve(col,kernel/kernel.sum(),mode='valid')
                       for col in padded.T],axis=1)
    delta = smooth-path
    # Reject movements too small to justify another spatial resampling.
    residual = np.diff(delta,axis=0)*[3,3,840]
    if not .86 <= np.percentile(np.linalg.norm(residual,axis=1),85) <= 12:
        return None
    delta[:,:2] /= [WIDTH,HEIGHT]
    if crop:
        delta[:,:2] /= .95
    dx,dy,angle = np.abs(delta.T)
    # Worst-case support for inverse mapping at all four corners. A constant
    # zoom prevents breathing. The extra inset includes the sampling kernel.
    extra = np.maximum(2*dx+angle*(1+2*dy)*HEIGHT/WIDTH,
                       2*dy+angle*(1+2*dx)*WIDTH/HEIGHT).max()
    if extra > .085:
        return None
    gain = min(.94,.038/max(extra,.001))
    return dict(zoom=round(1.004+extra*gain,6), offsets=np.round(delta*gain,7).tolist())


def estimate(item,shot,crop):
    if cv is None or shot.moment.photo or not 45 <= shot.frames <= 450:
        return None
    # Bounded scan at film rate. Skip letterboxed/portrait media where
    # the sampled coordinate system does not match the source.
    args = [root/'video/bin/ffmpeg','-nostdin','-v','error','-threads','4',
            '-ss',str(shot.start),'-i',item['path'],'-an','-frames:v',str(shot.frames),
            '-vf',f'fps={RATE},scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease:'
                  'flags=area,pad=640:360:(ow-iw)/2:(oh-ih)/2',
            '-pix_fmt','gray','-f','rawvideo','-']
    try:
        pixels = subprocess.check_output(args,timeout=100)
        frames = np.frombuffer(pixels,np.uint8).reshape(-1,HEIGHT,WIDTH)
        if len(frames) != shot.frames:
            return None
        sample = frames[::10]
        if min(sample[:,2].mean(),sample[:,-3].mean(),
               sample[:,:,2].mean(),sample[:,:,-3].mean()) < 8:
            return None
        # Ignore the timestamp at the bottom of the original throughout.
        steps = [step(a[:337],b[:337]) for a,b in zip(frames,frames[1:])]
        return trajectory(steps,crop)
    except (OSError,subprocess.SubprocessError,ValueError,cv.error):
        return None
