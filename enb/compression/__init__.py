"""Data compression: codecs, wrappers of external programs, compression experiments and distortion metrics."""

from .experiments import (CompressionResults, DecompressionResults, CompressionException, DecompressionException,
                          CompressionExperiment, LosslessCompressionExperiment, LossyCompressionExperiment,
                          GenericFilePropertiesTable, GeneralLosslessExperiment)
from .codecs import AbstractCodec, LosslessCodec, LossyCodec, NearLosslessCodec, PassthroughCodec
from .wrappers import (WrapperCodec, QuantizationWrapperCodec, JavaWrapperCodec, LittleEndianWrapper, ReindexWrapper,
                       PNGCodec, PNGWrapperCodec, PGMWrapperCodec, PAMWrapperCodec, FITSWrapperCodec, GiciLibHelper)
from .metrics import StructuralSimilarity, SpectralAngleTable
from .tarlite import TarliteWriter, TarliteReader, tarlite_files, untarlite_files
