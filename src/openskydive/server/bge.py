"""Offline BGE-small-zh-v1.5 encoder for short commands on Apple Silicon."""
from pathlib import Path

MODEL = Path.home() / "Library/Application Support/OpenSkydive/models/bge-small-zh-v1.5"


class Encoder:
    def __init__(self, directory=MODEL):
        import mlx.core as mx
        from tokenizers import Tokenizer

        self.mx = mx
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.weights = mx.load(str(directory / "model.safetensors"))
        mx.eval(self.weights)

    def encode(self, text):
        """BERT, 4 layers / 8 heads, normalized CLS pooling. No padding."""
        mx, w = self.mx, self.weights
        ids = self.tokenizer.encode(text).ids
        n = len(ids)
        if n > 512:
            raise ValueError("BGE input too long")

        def norm(x, name):
            return mx.fast.layer_norm(x, w[name + ".weight"], w[name + ".bias"], 1e-12)

        def linear(x, name):
            return mx.addmm(w[name + ".bias"], x, w[name + ".weight"].T)

        x = (w["embeddings.word_embeddings.weight"][mx.array(ids)]
             + w["embeddings.position_embeddings.weight"][:n]
             + w["embeddings.token_type_embeddings.weight"][0])
        x = norm(x, "embeddings.LayerNorm")
        for i in range(4):
            p = f"encoder.layer.{i}."
            q, k, v = (linear(x, p + "attention.self." + key).reshape(1, n, 8, 64).transpose(0, 2, 1, 3)
                       for key in ("query", "key", "value"))
            a = mx.fast.scaled_dot_product_attention(q, k, v, scale=0.125)
            a = a.transpose(0, 2, 1, 3).reshape(n, 512)
            x = norm(x + linear(a, p + "attention.output.dense"), p + "attention.output.LayerNorm")
            h = linear(x, p + "intermediate.dense")
            h = 0.5 * h * (1 + mx.erf(h * 0.7071067811865476))
            x = norm(x + linear(h, p + "output.dense"), p + "output.LayerNorm")
        cls = x[0]
        return cls / mx.linalg.norm(cls)
