"""Atom-level SMILES tokenizer for the decoder."""

import json
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

PAD, BOS, EOS, UNK = "[PAD]", "[BOS]", "[EOS]", "[UNK]"
SPECIAL_TOKENS = (PAD, BOS, EOS, UNK)
PAD_ID, BOS_ID, EOS_ID, UNK_ID = 0, 1, 2, 3

# Bracket atoms are one token; two-letter halogens and %NN ring closures stay whole.
_TOKEN_RE = re.compile(r"(\[[^\]]+\]|Br|Cl|%[0-9]{2}|[BCNOPSFIbcnops]|[0-9]|\(|\)|\.|=|#|-|\+|\\|/|:|~|@|\?|>|\*|\$)")


class TokenizationError(ValueError):
    """A SMILES string contains characters the tokenizer pattern does not cover."""


def split_smiles(smiles: str) -> list[str]:
    """Split a SMILES into tokens; raises TokenizationError if any character is left over."""
    tokens = _TOKEN_RE.findall(smiles)
    if sum(len(token) for token in tokens) != len(smiles):
        raise TokenizationError(f"cannot tokenize {smiles!r}")
    return tokens


class SmilesTokenizer:
    """Maps SMILES to token ids and back. Ids 0 to 3 are PAD, BOS, EOS, UNK."""

    def __init__(self, vocabulary: list[str]) -> None:
        if tuple(vocabulary[: len(SPECIAL_TOKENS)]) != SPECIAL_TOKENS:
            raise ValueError("vocabulary must start with the special tokens")
        self.vocabulary = list(vocabulary)
        self._token_to_id = {token: i for i, token in enumerate(self.vocabulary)}

    def __len__(self) -> int:
        return len(self.vocabulary)

    @classmethod
    def build(cls, smiles: Iterable[str], *, min_count: int = 20) -> "SmilesTokenizer":
        """Build a vocabulary from SMILES; tokens seen fewer than ``min_count`` times are left to UNK."""
        counts: Counter[str] = Counter()
        for item in smiles:
            try:
                counts.update(split_smiles(item))
            except TokenizationError:
                continue
        kept = sorted(token for token, count in counts.items() if count >= min_count)
        return cls([*SPECIAL_TOKENS, *kept])

    def encode(self, smiles: str) -> list[int] | None:
        """Token ids with BOS and EOS, or None when the SMILES has an unknown or untokenizable part."""
        try:
            tokens = split_smiles(smiles)
        except TokenizationError:
            return None
        ids = [self._token_to_id.get(token, UNK_ID) for token in tokens]
        if UNK_ID in ids:
            return None
        return [BOS_ID, *ids, EOS_ID]

    def decode(self, ids: Iterable[int]) -> str:
        """Tokens up to the first EOS, without special tokens."""
        out = []
        for i in ids:
            if i == EOS_ID:
                break
            if i in (PAD_ID, BOS_ID):
                continue
            out.append(self.vocabulary[i])
        return "".join(out)

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(self.vocabulary, indent=0))

    @classmethod
    def load(cls, path: Path) -> "SmilesTokenizer":
        return cls(json.loads(path.read_text()))
