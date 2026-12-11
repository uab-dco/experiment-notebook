#!/usr/bin/env python3
"""Module to handle PGM (P5) and PPM (P6) images
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2020/04/08"

from typing import TYPE_CHECKING
import sys
import re
import numpy as np

import enb
from enb.datasets.formats.png import PNGCurationTable

if TYPE_CHECKING:
    from typing import TypeAlias
    from collections.abc import Mapping
    from typing import Any
    import pandas as pd
    _Row: TypeAlias = pd.Series | Mapping[str, Any]


class PGMCurationTable(PNGCurationTable):
    """Given a directory tree containing PGM images, copy those images into
    a new directory tree in raw BSQ format adding geometry information tags to
    the output names recognized by `enb.datasets.images.load_array_bsq`.
    """
    dataset_files_extension = "pgm"


class PPMCurationTable(PNGCurationTable):
    """Given a directory tree containing PPM images, copy those images into
    a new directory tree in raw BSQ format adding geometry information tags to
    the output names recognized by `enb.datasets.images.load_array_bsq`.
    """
    dataset_files_extension = "ppm"


def read_pgm(input_path: str, byteorder: str = '>') -> np.ndarray:
    """Return image data from a raw PGM file as numpy array.
    Format specification: http://netpbm.sourceforge.net/doc/pgm.html

    (From answer:
    https://stackoverflow.com/questions/7368739/numpy-and-16-bit-pgm)
    """
    with open(input_path, 'rb') as input_file:
        buffer = input_file.read()
    try:
        header, width, height, maxval = re.search(
            br"(^P5\s(?:\s*#.*[\r\n])*"
            br"(\d+)\s(?:\s*#.*[\r\n])*"
            br"(\d+)\s(?:\s*#.*[\r\n])*"
            br"(\d+)\s)", buffer).groups()
    except AttributeError as ex:
        raise ValueError(f"Not a raw PGM file: '{input_path}'") from ex

    return np.frombuffer(
        buffer,
        dtype='u1' if int(maxval) < 256 else byteorder + 'u2',
        count=int(width) * int(height),
        offset=len(header)).reshape((int(width), int(height)), order="F")


def write_pgm(array: np.ndarray, bytes_per_sample: int, output_path: str, byteorder: str = ">") -> None:
    """Write a 2D array indexed with [x,y] into output_path with PGM format.
    """
    assert bytes_per_sample in [1, 2], \
        f"bytes_per_sample={bytes_per_sample} not supported"
    assert len(array.shape) == 2, "Only 2D arrays can be output as PGM"
    assert (array.astype(int) - array < 2 * sys.float_info.epsilon).all(), \
        "Only integer values can be stored in PGM"
    assert array.min() >= 0, "Only positive values can be stored in PGM"
    assert array.max() <= 2 ** (8 * bytes_per_sample) - 1, \
        f"All values should be representable in {bytes_per_sample} bytes " \
        f"(max is {array.max()}, bytes_per_sample={bytes_per_sample})"
    width, height = array.shape
    with open(output_path, "wb") as output_file:
        output_file.write(
            f"P5\n{width}\n{height}\n"
            f"{(2 ** (8 * bytes_per_sample)) - 1}\n".encode("utf-8"))
        array.swapaxes(0, 1).astype(f"{byteorder}u{bytes_per_sample}").tofile(
            output_file)


def read_ppm(input_path: str, byteorder: str = '>') -> np.ndarray:
    """Return image data from a raw PGM file as numpy array.
    Format specification: http://netpbm.sourceforge.net/doc/pgm.html

    (From answer:
    https://stackoverflow.com/questions/7368739/numpy-and-16-bit-pgm)
    """
    with open(input_path, 'rb') as input_file:
        buffer = input_file.read()
    try:
        header, width, height, maxval = re.search(
            rb"(^P6\s(?:\s*#.*[\r\n])*"
            rb"(\d+)\s(?:\s*#.*[\r\n])*"
            rb"(\d+)\s(?:\s*#.*[\r\n])*"
            rb"(\d+)\s)", buffer).groups()
    except AttributeError as ex:
        raise ValueError(f"Not a raw PGM file: '{input_path}'") from ex

    return np.frombuffer(
        buffer,
        dtype='u1' if int(maxval) < 256 else byteorder + 'u2',
        count=int(width) * int(height) * 3,
        offset=len(header)).reshape((3, int(width), int(height)),
                                    order="F").swapaxes(0, 2).swapaxes(0, 1)


def write_ppm(array: np.ndarray, bytes_per_sample: int, output_path: str) -> None:
    """Write a 3-component 3D array indexed with [x,y,z] into output_path
    with PPM format.
    """
    assert bytes_per_sample in [1], \
        f"bytes_per_sample={bytes_per_sample} not supported"
    assert len(array.shape) == 3, \
        f"Only 3D arrays can be output as PPM ({array.shape=})"
    assert (array.astype(int) - array < 2 * sys.float_info.epsilon).all(), \
        "Only integer values can be stored in PPM"
    assert array.min() >= 0, "Only positive values can be stored in PPM"
    assert array.max() <= 2 ** (8 * bytes_per_sample) - 1, \
        f"All values should be representable in {bytes_per_sample} bytes " \
        f"(max is {array.max()}, bytes_per_sample={bytes_per_sample})"
    width, height, component_count = array.shape
    assert component_count == 3, \
        f"Only 3D arrays can be output as PPM ({array.shape=})"

    with open(output_path, "wb") as output_file:
        output_file.write(
            f"P6\n{width}\n{height}\n"
            f"{(2 ** (8 * bytes_per_sample)) - 1}\n".encode("utf-8"))
        enb.datasets.images.dump_array_bip(
            array=array, file_or_path=output_file, dtype=np.uint8)


def read_pam(input_path: str, byteorder: str = '>') -> np.ndarray:
    """Return image data from a raw PAM file as a numpy array."""
    with open(input_path, 'rb') as input_file:
        buffer = input_file.read()

    try:
        match = re.search(
            rb"^P7\s+"
            rb"(WIDTH\s+(\d+)\s*)"
            rb"(HEIGHT\s+(\d+)\s*)"
            rb"(DEPTH\s+(\d+)\s*)"
            rb"(MAXVAL\s+(\d+)\s*)"
            rb"(TUPLTYPE\s+\w+\s*)"
            rb"ENDHDR\s",
            buffer
        )

        if not match:
            raise ValueError(f"Not a valid PAM file: '{input_path}'")

        width = int(match.group(2))
        height = int(match.group(4))
        depth = int(match.group(6))
        maxval = int(match.group(8))

    except AttributeError as ex:
        raise ValueError(f"Invalid PAM header in '{input_path}'") from ex

    dtype = 'u1' if maxval < 256 else byteorder + 'u2'

    offset = match.end()

    img = np.frombuffer(
        buffer,
        dtype=dtype,
        count=width * height * depth,
        offset=offset
    )

    if depth == 1:
        return img.reshape((int(height), int(width)), order="C")

    return img.reshape((int(depth), int(height), int(width)), order="F").swapaxes(0, 2).swapaxes(0, 1)


def write_pam(array: np.ndarray, bytes_per_sample: int, output_path: str, byteorder: str = ">") -> None:
    """
    Write a 3D array indexed with [height, width, channels] into output_path with PAM format.
    Supports up to 4 channels (Grayscale, RGB, RGBA).
    """
    array = np.squeeze(array)
    assert bytes_per_sample in [1, 2], f"bytes_per_sample={bytes_per_sample} not supported"
    assert len(array.shape) <= 4, "Only 3D arrays can be output as PAM (grayscale, alpha, RGB or RBGA)"
    assert (array.astype(int) - array < 2 * sys.float_info.epsilon).all(), "Only integer values can be stored in PAM"
    assert array.min() >= 0, "Only positive values can be stored in PAM"
    assert array.max() <= 2 ** (8 * bytes_per_sample) - 1, (
        f"All values should be representable in {bytes_per_sample} bytes "
        f"(max is {array.max()}, bytes_per_sample={bytes_per_sample})"
    )

    height, width = array.shape[:2]
    depth = 1 if len(array.shape) == 2 else array.shape[2]
    maxval = (2 ** (8 * bytes_per_sample)) - 1

    tupltype = {1: "GRAYSCALE", 2: "GRAYSCALE_ALPHA", 3: "RGB", 4: "RGB_ALPHA"}.get(depth, "UNKNOWN")

    with open(output_path, "wb") as output_file:
        output_file.write(
            f"P7\nWIDTH {width}\nHEIGHT {height}\nDEPTH {depth}\nMAXVAL {maxval}\nTUPLTYPE {tupltype}\nENDHDR\n".encode(
                "utf-8")
        )
        if depth == 1:
            array.astype(f"{byteorder}u{bytes_per_sample}").tofile(
                output_file)
        else:
            enb.datasets.images.dump_array_bip(
                array=array, file_or_path=output_file,
                dtype=np.uint8 if bytes_per_sample == 1 else np.uint16)
