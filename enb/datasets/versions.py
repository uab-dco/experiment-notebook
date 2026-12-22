#!/usr/bin/env python3
"""Versions of image datasets: reordered, quantized, cropped to a divisible size and reindexed copies.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import json
import math
import os
import numpy as np
from enb.datasets.images import ImageGeometryTable, _dtype_tag_regex, dump_array_bsq, load_array, load_array_bsq
import enb
from enb.datasets import files

if TYPE_CHECKING:
    import pandas as pd


class ImageVersionTable(files.FileVersionTable, ImageGeometryTable):
    """Transform all images and save the transformed versions.
    """
    # pylint: disable=abstract-method
    dataset_files_extension = "raw"

    def __init__(self, version_base_dir: str, version_name: str,
                 original_base_dir: str | None = None, csv_support_path: str | None = None,
                 check_generated_files: bool = True,
                 original_properties_table: files.FilePropertiesTable | None = None) -> None:
        # pylint: disable=too-many-arguments
        if original_properties_table is None:
            original_properties_table = ImageGeometryTable(base_dir=original_base_dir)
        elif isinstance(original_properties_table, type):
            original_properties_table = original_properties_table(base_dir=original_base_dir)

        super().__init__(version_base_dir=version_base_dir,
                         version_name=version_name,
                         original_properties_table=original_properties_table,
                         original_base_dir=original_base_dir,
                         csv_support_path=csv_support_path,
                         check_generated_files=check_generated_files)


class BIPToBSQ(ImageVersionTable):
    """Convert raw images (no header) from band-interleaved pixel order (BIP)
    to band-sequential order (BSQ).
    """
    dataset_files_extension = "bip"
    array_order = "bip"

    def __init__(self, version_base_dir: str,
                 original_base_dir: str | None = None, csv_support_path: str | None = None,
                 original_properties_table: files.FilePropertiesTable | None = None) -> None:
        super().__init__(version_base_dir=version_base_dir,
                         version_name=self.__class__.__name__,
                         original_base_dir=original_base_dir,
                         csv_support_path=csv_support_path,
                         check_generated_files=False,
                         original_properties_table=original_properties_table)

    def version(self, input_path: str, output_path: str, row: pd.Series) -> None:
        if input_path.endswith(f".{self.dataset_files_extension}"):
            output_path = output_path[:-4] + ".raw"
        dump_array_bsq(load_array(file_or_path=input_path,
                                  image_properties_row=row,
                                  order=self.array_order),
                       file_or_path=output_path)


class BILToBSQ(BIPToBSQ):
    """Convert raw images (no header) from band-interleaved line order (BIL)
    to band-sequential order (BSQ).
    """
    dataset_files_extension = "bil"
    array_order = "bil"


class QuantizedImageVersion(ImageVersionTable):
    """Apply uniform quantization and store the results.
    """
    dataset_files_extension = "raw"

    def __init__(self, version_base_dir: str, qstep: int,
                 original_base_dir: str | None = None, csv_support_path: str | None = None,
                 check_generated_files: bool = True,
                 original_properties_table: files.FilePropertiesTable | None = None) -> None:
        """
        :param version_base_dir: path to the versioned base directory
          (versioned directories preserve names and structure within
          the base dir)
        :param qstep: quantization step of the uniform quantizer.
        :param version_name: arbitrary name of this file version
        :param original_base_dir: path to the original directory
          (it must contain all indices requested later with self.get_df()).
          If None, options.base_dataset_dir is used
        :param original_properties_table: instance of the file properties subclass
          to be used when reading the original data to be versioned.
          If None, a FilePropertiesTable is instanced automatically.
        :param csv_support_path: path to the file where results (of the
          versioned data) are to be long-term stored. If None, one is assigned
          by default based on options.persistence_dir.
        :param check_generated_files: if True, the table checks that
          each call to version() produces
          a file to output_path. Set to false to create arbitrarily named output files.
        """
        # pylint: disable=too-many-arguments
        assert qstep == int(qstep)
        assert 1 <= qstep <= 65535
        qstep = int(qstep)
        ImageVersionTable.__init__(self, version_base_dir=version_base_dir,
                                   version_name=f"{self.__class__.__name__}_qstep{qstep}",
                                   original_base_dir=original_base_dir,
                                   csv_support_path=csv_support_path,
                                   check_generated_files=check_generated_files,
                                   original_properties_table=original_properties_table)
        self.qstep = qstep

    def version(self, input_path: str, output_path: str, row: pd.Series) -> None:
        """Apply uniform quantization and store the results.
        """
        img = load_array_bsq(file_or_path=input_path, image_properties_row=row)
        if math.log2(self.qstep) == int(math.log2(self.qstep)):
            img >>= int(math.log2(self.qstep))
        else:
            img //= self.qstep
        dump_array_bsq(array=img, file_or_path=output_path)


class DivisibleSizeVersion(ImageVersionTable):
    """Crop the spatial dimensions of all (raw) images in a directory so that they are
    all multiple of a given number. Useful for quickly curating datasets that can be divided
    into blocks of a given size.
    """

    def __init__(self,
                 version_base_dir: str,
                 dimension_size_multiple: int,
                 original_base_dir: str | None = None,
                 csv_support_path: str | None = None,
                 original_properties_table: files.FilePropertiesTable | None = None) -> None:
        """
        :param version_base_dir: path to the versioned base directory
          (versioned directories preserve names and structure within
          the base dir)
        :param dimension_size_multiple: the x and y dimensions of each image are cropped so that
          they become a multiple of this value, which must be strictly positive.
          If the image is smaller than this value in either
          the x dimension, the y dimension, or both, a ValueError is raised.
        :param original_base_dir: path to the original directory
          (it must contain all indices requested later with self.get_df()).
          If None, `enb.config.options.base_dataset_dir` is used
        :param original_properties_table: instance of the file properties
          subclass to be used when reading the original data to be versioned.
          If None, an enb.datasets.images.ImageGeometryTable is instanced automatically.
        :param csv_support_path: path to the file where results (of the
          versioned data) are to be long-term stored. If None, one is assigned
          by default based on options.persistence_dir.
      """
        super().__init__(version_base_dir=version_base_dir,
                         version_name="CropDimensionsMultiple",
                         original_base_dir=original_base_dir,
                         csv_support_path=csv_support_path,
                         check_generated_files=False,
                         original_properties_table=original_properties_table)
        assert dimension_size_multiple > 0, dimension_size_multiple
        self.dimension_size_multiple = dimension_size_multiple

    def version(self, input_path: str, output_path: str, row: pd.Series) -> None:
        img = enb.datasets.images.load_array_bsq(file_or_path=input_path)
        width, height, component_count = img.shape
        if min(height, width) < self.dimension_size_multiple:
            raise ValueError(f"Image {input_path} is too small ({self.dimension_size_multiple=})")

        cropped_width = self.dimension_size_multiple * (width // self.dimension_size_multiple)
        cropped_height = self.dimension_size_multiple * (height // self.dimension_size_multiple)
        output_path = os.path.join(
            os.path.dirname(output_path),
            os.path.basename(output_path).replace(
                f"{component_count}x{height}x{width}",
                f"{component_count}x{cropped_height}x{cropped_width}"))

        enb.datasets.images.dump_array_bsq(array=img[:cropped_width, :cropped_height, :],
                                 file_or_path=output_path)


class ReindexedVersion(ImageVersionTable):
    """Read the N unique (signed or unsigned) sample values in a file, 
    apply a bijective mapping between the original sample values and 
    the index values in [0, 1, ..., N-1]. The resulting indices are stored
    as unsigned integers using `width_bytes` bytes in the same order as the original samples.
    
    The output files share the name of the originals, except for enb data type name tags
    (e.g., u16be, s16le, etc.), which are transformed to u8be, u16be or u32be depending
    on the value of `width_bytes`.
    
    In addition to the index data, a second file is created that contains a list of the 
    unique original sample values as well as the original data type. 
    This file is needed to reconstruct the original data from the indices, 
    although no attempt is made at compressing this data. 
    This second file has the same name as the output index file, with the addition of ".meta"
    at the end of it.     
    """

    def __init__(self,
                 version_base_dir: str,
                 width_bytes: int,
                 version_name: str = "reindex",
                 original_base_dir: str | None = None, csv_support_path: str | None = None,
                 original_properties_table: files.FilePropertiesTable | None = None) -> None:
        """       
        :param version_base_dir: path to the output dir where the versioned data is to be stored
        :param width_bytes: number of bytes per output index
        """
        super().__init__(
            version_base_dir=version_base_dir,
            version_name=version_name,
            original_base_dir=original_base_dir,
            csv_support_path=csv_support_path,
            check_generated_files=False,
            original_properties_table=original_properties_table)
        assert width_bytes in [1, 2, 4], f"Invalid output index word width in bytes"
        self.width_bytes = width_bytes

    def get_reindex_path(self, input_path: str) -> str:
        """Return the path of the reindexed version of input_path, assuming that it is written in the same
        form as original_base_dir: it is in the same place of the version dir as input_path is in the original dir
        (only the leading original_base_dir is replaced), with the data type tag of its name replaced
        (see :meth:`reindexed_name_path`)."""
        return self.reindexed_name_path(
            files._replace_base_dir(input_path, self.original_base_dir, self.version_base_dir))

    def reindexed_name_path(self, versioned_path: str) -> str:
        """Replace the first data type tag in the name of versioned_path (as a whole token, delimited by
        non-alphanumeric characters or the ends of the name) with the tag of the output indices."""
        name = os.path.basename(versioned_path)
        match = _dtype_tag_regex.search(name)
        if match is None:
            return versioned_path
        return os.path.join(
            os.path.dirname(versioned_path),
            name[:match.start()] + f"u{8 * self.width_bytes}be" + name[match.end():])

    def version(self, input_path: str, output_path: str, row: pd.Series) -> None:
        # Load data and reindex it
        array = load_array_bsq(file_or_path=input_path, image_properties_row=row)
        reindex_array = np.zeros(shape=array.shape, dtype=f">u{self.width_bytes}")
        unique_values = np.unique(array)
        if len(unique_values) > 2 ** (8 * self.width_bytes):
            raise ValueError(
                f"Trying to reindex into a {self.width_bytes}-byte file "
                f"but there are {len(unique_values)} (too many) unique values.")
        for i, val in enumerate(unique_values):
            reindex_array[array == val] = i

        # Get output paths and save the output
        # output_path is where the versioned file of input_path is expected (in the version dir)
        reindex_path = self.reindexed_name_path(output_path)
        side_info_path = f"{reindex_path}.meta"
        dump_array_bsq(array=reindex_array, file_or_path=reindex_path)
        with open(side_info_path, "w", encoding="utf-8") as side_info_file:
            side_info_file.write(json.dumps(
                obj=dict(original_dtype=str(array.dtype),
                         unique_values=str(list(unique_values)))))
