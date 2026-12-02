"""FP32 temporal network and differentiable route/speed decoding."""
import torch
from torch import nn

OFFSETS = (.5, 1., 2., 3., 4., 6., 8., 12.)
INTERVALS = 20
MASS_KG = 1696.


class Planner(nn.Module):
    def __init__(self, stats, temporal=True):
        super().__init__()
        self.temporal = temporal
        for name, (mean, scale) in stats.items():
            self.register_buffer(name+'_mean', torch.tensor(mean, dtype=torch.float32))
            self.register_buffer(name+'_scale', torch.tensor(scale, dtype=torch.float32))
        self.register_buffer('object_velocity_columns', torch.tensor(
            [float(i in (2, 3, 6, 7)) for i in range(18)]))
        self.object_encoder = nn.Sequential(nn.Linear(19, 32), nn.ReLU(), nn.Linear(32, 32), nn.ReLU())
        self.backbone = nn.GRUCell(82, 128) if temporal else nn.Sequential(nn.Linear(82, 128), nn.ReLU())
        self.output = nn.Sequential(nn.Linear(128, 64), nn.ReLU(), nn.Linear(64, INTERVALS+1))

    def forward(self, ego, route, objects, history_mask, route_mask, object_mask, velocity_mask):
        ego_normalized = (ego-self.ego_mean)/self.ego_scale
        route_normalized = (route-self.route_mean)/self.route_scale
        objects_normalized = (objects-self.objects_mean)/self.objects_scale
        known = 1.-(1.-velocity_mask.unsqueeze(-1))*self.object_velocity_columns
        encoded = self.object_encoder(torch.cat((objects_normalized*known, velocity_mask.unsqueeze(-1)), dim=-1))
        pooled = (encoded*object_mask.unsqueeze(-1)).amax(dim=-2)
        inputs = torch.cat((ego_normalized, (route_normalized*route_mask.unsqueeze(-1)).flatten(2),
                            route_mask, pooled), dim=-1)
        if self.temporal:
            hidden = inputs.new_zeros((inputs.shape[0], 128))
            for row in range(12):
                active = history_mask[:, row:row+1]
                updated = self.backbone(inputs[:, row], hidden)
                hidden = active*updated+(1.-active)*hidden
        else:
            hidden = self.backbone(inputs[:, -1]*history_mask[:, -1:])
        output = self.output(hidden)
        trajectory = decode(ego[:, -1], route[:, -1], route_mask[:, -1], output[:, :INTERVALS])
        return trajectory, trajectory[:, 2, 3:4], output[:, -1:].sigmoid()


def decode(ego, route, route_mask, logits):
    cap = ego[:, 5].clamp(0, 2)
    acc = ((.9*ego[:, 6]-ego[:, 9])/MASS_KG).clamp(0, .64999)
    dec = ((.9*ego[:, 7]+ego[:, 8])/MASS_KG).clamp(0, .99999)
    v = ego[:, 0].clamp(0, 2)
    speeds = [v]
    for step in range(INTERVALS):
        # A learned signed acceleration consumes only the currently available force.
        request = logits[:, step].tanh()
        change = .1*(request.clamp(min=0)*acc+request.clamp(max=0)*dec)
        v = torch.maximum(v-.1*dec, torch.minimum(cap, v+change)).clamp(0, 2)
        speeds.append(v)
    speed = torch.stack(speeds, dim=1)
    ds = .05*(speed[:, 1:]+speed[:, :-1])
    advance = torch.cat((torch.zeros_like(speed[:, :1]), ds.cumsum(1)), dim=1)
    heading = ego[:, 4:5]
    cross = ego[:, 3:4]
    offset = torch.cat((-cross*heading.sin(), -cross*heading.cos(), -heading), dim=1)
    tangent = torch.cat((heading.cos(), -heading.sin(), torch.zeros_like(heading)), dim=1)
    prior = offset
    path = offset.unsqueeze(1)+advance.unsqueeze(-1)*tangent.unsqueeze(1)
    previous_distance = 0.
    for index, distance in enumerate(OFFSETS):
        knot = torch.where(route_mask[:, index:index+1]>0, route[:, index, :3],
                           prior+(distance-previous_distance)*tangent)
        fraction = ((advance-previous_distance)/(distance-previous_distance)).clamp(0, 1)
        between = prior.unsqueeze(1)+fraction.unsqueeze(-1)*(knot-prior).unsqueeze(1)
        path = torch.where(((advance>=previous_distance) & (advance<=distance)).unsqueeze(-1), between, path)
        prior = knot
        previous_distance = distance
    t = (advance/4.).clamp(max=1.)
    rest = (1.-t).square()
    blend = rest*(1.+2.*t)
    x = path[:, :, 0]-offset[:, :1]*blend
    y = path[:, :, 1]-offset[:, 1:2]*blend-advance*rest*offset[:, 2:3].sin()
    yaw = path[:, :, 2]-offset[:, 2:3]*blend
    zero = torch.zeros_like(speed[:, :1])
    return torch.stack(tuple(torch.cat((zero, p[:, 1:]), 1) for p in (x, y, yaw))+(speed,), dim=-1)
