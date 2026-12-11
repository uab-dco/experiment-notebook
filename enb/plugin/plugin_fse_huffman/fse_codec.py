#!/usr/bin/env python3
"""FSE codec wrapper
"""
__author__ = "Òscar Maireles and Miguel Hernández-Cabronero"
__since__ = "2021/06/01"

import os
from enb import icompression

class FSE(icompression.WrapperCodec, icompression.LosslessCodec):
    def __init__(self) -> None:
        icompression.WrapperCodec.__init__(
            self,
            compressor_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "fse"),
            decompressor_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "fse"),
            param_dict=None, output_invocation_dir=None)

    def get_compression_params(self, original_path: str, compressed_path: str, original_file_info) -> str:
        return f"-e -f {original_path} {compressed_path}"

    def get_decompression_params(self, compressed_path: str, reconstructed_path: str, original_file_info) -> str:
        return f"-e -d -f {compressed_path} {reconstructed_path}"

    @property
    def label(self) -> str:
        return "FSE"
