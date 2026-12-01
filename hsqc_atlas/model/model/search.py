"""Beam search and teacher-forced scoring for the SMILES decoder."""

import torch
from torch import Tensor

from hsqc_atlas.model.data.tokenizer import BOS_ID, EOS_ID, PAD_ID, UNK_ID
from hsqc_atlas.model.model.network import HSQCModel


@torch.no_grad()
def beam_search(
    model: HSQCModel, memory: Tensor, memory_padding: Tensor, *, beam_size: int, max_tokens: int
) -> tuple[Tensor, Tensor, Tensor]:
    """Batched beam search.

    Returns:
        tokens (batch, beam, length) starting with BOS and padded after EOS,
        log-probabilities (batch, beam) summed over generated tokens including EOS
        (-inf for hypotheses that do not exist), and
        finished (batch, beam), False for hypotheses that hit ``max_tokens`` without EOS.
    """
    batch, device = memory.size(0), memory.device
    memory = memory.repeat_interleave(beam_size, dim=0)
    memory_padding = memory_padding.repeat_interleave(beam_size, dim=0)
    sequences = torch.full((batch * beam_size, 1), BOS_ID, dtype=torch.long, device=device)
    scores = torch.full((batch, beam_size), float("-inf"), device=device)
    scores[:, 0] = 0.0
    finished = torch.zeros(batch * beam_size, dtype=torch.bool, device=device)
    row_base = (torch.arange(batch, device=device) * beam_size).unsqueeze(1)

    for _ in range(max_tokens - 1):
        logits = model.decode(memory, memory_padding, sequences)[:, -1]
        log_probs = torch.log_softmax(logits.float(), dim=-1)
        vocab = log_probs.size(-1)
        # A finished hypothesis can only be extended by PAD, at no cost; a live one never emits PAD or BOS.
        log_probs[:, [PAD_ID, BOS_ID, UNK_ID]] = float("-inf")
        log_probs[finished] = float("-inf")
        log_probs[finished, PAD_ID] = 0.0
        candidates = (scores.unsqueeze(-1) + log_probs.view(batch, beam_size, vocab)).view(batch, -1)
        scores, flat_index = candidates.topk(beam_size, dim=-1)
        source = (row_base + torch.div(flat_index, vocab, rounding_mode="floor")).view(-1)
        token = (flat_index % vocab).view(-1)
        sequences = torch.cat([sequences[source], token.unsqueeze(1)], dim=1)
        finished = finished[source] | (token == EOS_ID)
        if bool(finished.all()):
            break

    return sequences.view(batch, beam_size, -1), scores, finished.view(batch, beam_size)


@torch.no_grad()
def score_sequences(model: HSQCModel, memory: Tensor, memory_padding: Tensor, tokens: Tensor) -> tuple[Tensor, Tensor]:
    """Teacher-forced log-probability of given sequences.

    Args:
        memory, memory_padding: one row per sequence.
        tokens: (n, length) starting with BOS, ending with EOS, then PAD.

    Returns:
        (summed log-probability of the tokens after BOS, number of those tokens).
    """
    logits = model.decode(memory, memory_padding, tokens[:, :-1])
    log_probs = torch.log_softmax(logits.float(), dim=-1)
    targets = tokens[:, 1:]
    token_log_probs = log_probs.gather(-1, targets.unsqueeze(-1)).squeeze(-1)
    real = targets != PAD_ID
    return (token_log_probs * real).sum(dim=1), real.sum(dim=1)


def sequence_lengths(tokens: Tensor) -> Tensor:
    """Number of generated tokens (everything after BOS that is not PAD)."""
    return (tokens[..., 1:] != PAD_ID).sum(dim=-1)
