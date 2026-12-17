"""Replay camera geometry. World +Y is up; yaw 0 looks +Z; positive pitch down.

Normalized screen coordinates: (0,0) top left, (1,1) bottom right.
fieldOfView is vertical, based on pixel calibration in this workspace.
"""
import math


def add(a, b): return tuple(x + y for x, y in zip(a, b))
def sub(a, b): return tuple(x - y for x, y in zip(a, b))
def mul(a, s): return tuple(x * s for x in a)
def dot(a, b): return sum(x * y for x, y in zip(a, b))
def length(a): return math.sqrt(dot(a, a))
def lerp(a, b, u): return add(mul(a, 1-u), mul(b, u))
def xyz(p): return tuple(p[k] for k in ('x', 'y', 'z'))
def obj(p): return dict(zip(('x', 'y', 'z'), p))


def basis(yaw, pitch):
    y, p = map(math.radians, (yaw, pitch))
    forward = (math.sin(y)*math.cos(p), -math.sin(p), math.cos(y)*math.cos(p))
    right = (math.cos(y), 0, -math.sin(y))
    up = (math.sin(y)*math.sin(p), math.cos(p), math.cos(y)*math.sin(p))
    return forward, right, up


def project(point, pose, aspect=16/9):
    f, r, u = basis(pose['cameraRotation']['x'], pose['cameraRotation']['y'])
    delta = sub(xyz(point), xyz(pose['cameraPosition']))
    depth = dot(delta, f)
    if depth <= 1: return None
    tan = math.tan(math.radians(pose['fieldOfView']/2))
    return (.5+dot(delta, r)/(2*depth*tan*aspect),
            .5-dot(delta, u)/(2*depth*tan), depth)


def pose_for_subject(point, screen, distance, yaw, pitch, fov, aspect=16/9):
    """Place a body-center target at an exact normalized screen coordinate."""
    f, r, u = basis(yaw, pitch)
    tan = math.tan(math.radians(fov/2))
    offset = add(mul(f, distance), add(mul(r, (screen[0]-.5)*2*distance*tan*aspect),
                                     mul(u, (.5-screen[1])*2*distance*tan)))
    return {'cameraPosition': obj(sub(xyz(point), offset)),
            'cameraRotation': {'x': yaw, 'y': pitch, 'z': 0}, 'fieldOfView': fov}


def body_box(point, pose, height=300, radius=130, aspect=16/9):
    pixels = []
    # A box of conservative model probes, independent of weapon/effect attachments.
    for y in (0, height):
        for x in (-radius, radius):
            for z in (-radius, radius):
                q = project({'x':point['x']+x, 'y':point['y']+y, 'z':point['z']+z}, pose, aspect)
                if q is None: return None
                pixels.append(q)
    return (min(p[0] for p in pixels), min(p[1] for p in pixels),
            max(p[0] for p in pixels), max(p[1] for p in pixels))


def intersects(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def angle(a, b):
    fa = basis(a['cameraRotation']['x'], a['cameraRotation']['y'])[0]
    fb = basis(b['cameraRotation']['x'], b['cameraRotation']['y'])[0]
    return math.degrees(math.acos(max(-1, min(1, dot(fa, fb)))))


def side_of_line(point, a, b):
    """Signed world XZ distance numerator from fixed ordered action line."""
    return (b['x']-a['x'])*(point['z']-a['z'])-(b['z']-a['z'])*(point['x']-a['x'])


def look_at(position, target):
    dx, dy, dz = sub(xyz(target), xyz(position))
    return {'x':math.degrees(math.atan2(dx,dz)),
            'y':math.degrees(math.atan2(-dy,math.hypot(dx,dz))), 'z':0}


def rotation_for_screen_target(position,target,screen,fov,aspect=16/9,reference=None):
    """Inverse roll-zero projection. Raises ValueError for infeasible geometry.

    The second pitch branch matters beyond the zenith; choose the valid branch
    nearest the supplied authored/interpolated rotation, not an arbitrary flip.
    """
    values=[*xyz(position),*xyz(target),*screen,fov,aspect]
    if len(screen)!=2 or not all(math.isfinite(v) for v in values) or not 1<fov<175 or aspect<=0:
        raise ValueError('Screen-track requires finite geometry and valid vertical FOV/aspect')
    dx,dy,dz=sub(xyz(target),xyz(position));distance=length((dx,dy,dz))
    if not math.isfinite(distance) or distance<=1:raise ValueError('Screen-track target is too close or nonfinite')
    tan=math.tan(math.radians(fov/2));kr=(screen[0]-.5)*2*tan*aspect;ku=(.5-screen[1])*2*tan
    norm=math.sqrt(1+kr*kr+ku*ku)
    ratio=(dy/distance)*norm/math.sqrt(1+ku*ku)
    if not math.isfinite(ratio) or abs(ratio)>1+1e-10:
        raise ValueError('Screen-track requested screen coordinate is infeasible for roll-zero rotation')
    beta=math.asin(max(-1,min(1,ratio)));alpha=math.atan(ku);candidates=[]
    for pitch in [alpha-beta,alpha-(math.pi-beta)]:
        yaw=math.atan2(dx,dz)-math.atan2(kr,math.cos(pitch)+ku*math.sin(pitch))
        rot={'x':(math.degrees(yaw)+180)%360-180,'y':(math.degrees(pitch)+180)%360-180,'z':0}
        pose={'cameraPosition':position,'cameraRotation':rot,'fieldOfView':fov}
        q=project(target,pose,aspect)
        if q is None or not all(math.isfinite(v) for v in q) or max(abs(q[i]-screen[i]) for i in [0,1])>1e-7:continue
        ref=reference or {'x':rot['x'],'y':0}
        score=sum(abs((rot[k]-ref[k]+180)%360-180) for k in ['x','y'])
        candidates.append((score,rot))
    if not candidates:raise ValueError('Screen-track target is behind/too close or inverse projection failed')
    return min(candidates,key=lambda item:item[0])[1]


def angular_lerp(a,b,u):
    return a + ((b-a+180)%360-180)*u
