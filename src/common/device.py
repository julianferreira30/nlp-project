"""Seleccion de dispositivo de computo.

CERA asume CUDA y elige la GPU menos cargada leyendo `nvidia-smi`
(`utils.get_free_gpu`). Este proyecto corre en Apple Silicon, por lo que la
prioridad es CUDA -> MPS -> CPU.
"""

import subprocess

import torch


def get_free_gpu() -> int | None:
    """Devuelve el indice de la GPU CUDA con mas memoria libre.

    Returns:
        int | None: Indice de la GPU menos cargada, o None si `nvidia-smi`
            no esta disponible (caso habitual en macOS).
    """
    try:
        output = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=memory.free",
                "--format=csv,nounits,noheader",
            ],
            encoding="utf-8",
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None

    free = [int(x) for x in output.strip().split("\n") if x.strip()]
    if not free:
        return None

    return free.index(max(free))


def get_device() -> torch.device:
    """Devuelve el mejor dispositivo disponible.

    Returns:
        torch.device: `cuda:<i>` si hay GPU NVIDIA, `mps` en Apple Silicon,
            o `cpu` como ultimo recurso.
    """
    gpu_id = get_free_gpu()
    if gpu_id is not None and torch.cuda.is_available():
        return torch.device(f"cuda:{gpu_id}")

    if torch.backends.mps.is_available():
        return torch.device("mps")

    return torch.device("cpu")
