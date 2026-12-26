"""Conservative short-time noise attenuation for local 16 kHz commands."""


def clean(wave):
    import numpy as np

    # 32 ms frames, half overlap. Estimate stable background per frequency
    # from the quieter portions, never assume the first frames are silent.
    n, hop = 512, 256
    padded = np.pad(wave, (hop, n))
    window = np.hanning(n + 1)[:-1] ** 0.5
    frames = np.lib.stride_tricks.sliding_window_view(padded, n)[::hop]
    spectrum = np.fft.rfft(frames * window)
    power = np.abs(spectrum) ** 2
    noise = np.quantile(power, .20, axis=0)
    gain = np.sqrt(np.clip(1 - 2 * noise / (power + 1e-10), .20, 1))
    gain[:, :3] *= .12
    filtered = np.fft.irfft(spectrum * gain) * window
    out = np.zeros_like(padded)
    for i, frame in enumerate(filtered):
        out[i*hop:i*hop+n] += frame
    return out[hop:hop+len(wave)].astype(np.float32)
