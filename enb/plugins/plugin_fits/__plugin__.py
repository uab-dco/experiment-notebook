import enb.plugins


class FITSPlugin(enb.plugins.Plugin):
    name = "fits"
    label = "FITS file support (astropy) for enb.datasets.formats.fits: FITSVersionTable and FITSWrapperCodec"
    tags = {"image", "data compression"}
    contrib_authors = ["The Astropy Collaboration"]
    contrib_reference_urls = ["https://www.astropy.org"]
    required_pip_modules = ["astropy"]
    tested_on = {"linux"}
