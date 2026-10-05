"""Small configurable GRU and five-minute categorical forecast head."""
from dataclasses import dataclass, asdict
import torch
from torch import nn
from torch.nn.utils.rnn import pack_padded_sequence, pad_packed_sequence
from .contract import INPUT_SIZE, SCHEMA_VERSION, FEATURES

HORIZON_SECONDS = 300
BUCKET_BOUNDARIES = (-0.20, -0.05, 0.05, 0.20)


def return_bucket(value: float) -> int:
    import math
    if not math.isfinite(value) or value < -1:
        raise ValueError('Invalid simple return')
    return sum(value >= boundary for boundary in BUCKET_BOUNDARIES)


@dataclass(frozen=True)
class ModelConfig:
    hidden_size: int = 32
    layers: int = 1


class AlphaGRU(nn.Module):
    def __init__(self, config=ModelConfig()):
        super().__init__()
        if config.hidden_size < 1 or config.layers < 1:
            raise ValueError('Model dimensions must be positive')
        self.config = config
        self.gru = nn.GRU(INPUT_SIZE, config.hidden_size, config.layers, batch_first=True)
        self.head = nn.Linear(config.hidden_size, 5)

    def forward(self, inputs, hidden=None, lengths=None):
        """Prepared inputs [coins, time, 9]; returns logits, hidden, padding mask.

        Callers must mask padding AND non-final internal transaction events in
        any loss. The separate trial harness owns optimization, not this model.
        """
        if inputs.ndim != 3 or inputs.shape[-1] != INPUT_SIZE or inputs.shape[1] == 0:
            raise ValueError(f'Expected nonempty [coins,time,{INPUT_SIZE}] inputs')
        if not torch.isfinite(inputs).all():
            raise ValueError('Nonfinite model input')
        b, t, _ = inputs.shape
        if lengths is None:
            lengths = torch.full((b,), t, dtype=torch.long)
        lengths = torch.as_tensor(lengths, dtype=torch.long, device='cpu')
        if lengths.shape != (b,) or (lengths <= 0).any() or (lengths > t).any():
            raise ValueError('Invalid sequence lengths')
        packed = pack_padded_sequence(inputs, lengths, batch_first=True, enforce_sorted=False)
        output, hidden = self.gru(packed, hidden)
        output, _ = pad_packed_sequence(output, batch_first=True, total_length=t)
        valid = torch.arange(t, device=inputs.device)[None, :] < lengths.to(inputs.device)[:, None]
        return self.head(output), hidden, valid


def save_checkpoint(path, model, scaler):
    torch.save(dict(schema=SCHEMA_VERSION, features=list(FEATURES), config=asdict(model.config),
                    horizon=HORIZON_SECONDS, boundaries=list(BUCKET_BOUNDARIES),
                    weights=model.state_dict(), mean=scaler.mean, scale=scaler.scale,
                    scaler_fitted=scaler.fitted), path)


def load_checkpoint(path):
    from .features import Standardizer
    saved = torch.load(path, map_location='cpu', weights_only=True)
    if (saved['schema'] != SCHEMA_VERSION or saved['features'] != list(FEATURES)
            or saved['horizon'] != HORIZON_SECONDS or saved['boundaries'] != list(BUCKET_BOUNDARIES)):
        raise ValueError('Incompatible feature/forecast contract')
    scaler = Standardizer()
    mean, scale = saved['mean'], saved['scale']
    if mean.shape != scaler.mean.shape or scale.shape != scaler.scale.shape or not torch.isfinite(mean).all() or not torch.isfinite(scale).all() or (scale <= 0).any():
        raise ValueError('Invalid normalization state')
    scaler.mean, scaler.scale, scaler.fitted = mean, scale, saved['scaler_fitted']
    model = AlphaGRU(ModelConfig(**saved['config']))
    model.load_state_dict(saved['weights'])
    model.eval()
    return model, scaler
