"""enb.compression: data compression in enb.
"""

from .experiments import *
from . import codecs
from . import icompression
from . import wrappers

from . import tarlite
from enb.datasets.formats import fits
from enb.datasets.formats import jpg
from enb.datasets.formats import pgm
from enb.datasets.formats import png
