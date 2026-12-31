import os, re, time
from requests import ReadTimeout
from owslib.wcs import WebCoverageService
from trim_core.algorithms.utils import get_geojson_bbox, loggy_safe


class NoCoverageError(Exception):
    pass


class WCSHelper:
    """
    Helper class to pull land coverage data from NLCD WCS endpoints

    WCS endpoint location examples
        https://www.mrlc.gov/data-services-page > Annual NLCD > Land Cover > WCS
        https://www.mrlc.gov/data-services-page > Legacy Land Cover > NLCD 2001 HAWAII Land Cover > WCS
    """

    service_regions = ["L48", "AK", "HI", "PR"]

    wcs_version = "1.0.0"
    output_fp = os.getcwd()

    def __init__(self, map_layer: dict, output_fp=None):
        if output_fp:
            self.output_fp = output_fp
        self.bbox = get_geojson_bbox(map_layer, as_meters=True)

    def set_service(self, region="L48"):
        region = region.upper()
        if region == "AK":
            self._wcs_ak()
        elif region == "HI":
            self._wcs_hi()
        elif region == "PR":
            self._wcs_pr()
        else:
            self._wcs_default()

        loggy_safe(f"Using WCS endpoint [{region} / {self.wcs_timeslice}]")
        self.wcs = WebCoverageService(self.wcs_url, version=self.wcs_version)

        available_layers = list(self.wcs.contents.keys())
        loggy_safe(f"Available layers: {available_layers}")
        self.layer = self.wcs[available_layers[0]]

    def get_geotiff(self):
        loggy_safe(f"Requesting GeoTIFF subset for bbox {self.bbox}")
        response = self._with_retries(
            "GetCoverage",
            lambda: self.wcs.getCoverage(
                identifier=self.layer.id,
                bbox=self.bbox,
                crs="EPSG:5070",
                format="GeoTIFF",
                time=[self.wcs_timeslice],
                resx=30,
                resy=30,
            ),
        )
        response_body = self._validate_response(response)

        output_tif = os.path.join(self.output_fp, "nlcd_wcs_output.tif")
        with open(output_tif, "wb") as tif_file:
            loggy_safe(f"Writing GeoTIFF to {output_tif}...")
            tif_file.write(response_body)

        size_bytes = os.path.getsize(output_tif)
        loggy_safe(f"GeoTIFF size: {size_bytes / 1024:.1f} KB ({size_bytes:,} bytes)")
        return output_tif

    def _wcs_default(self):
        """Lower 48"""
        self.wcs_url = "https://dmsdata.cr.usgs.gov/geoserver/mrlc_Land-Cover-Native_conus_year_data/wcs"
        self.wcs_timeslice = "2025-01-01T00:00:00.000Z"

    def _wcs_ak(self):
        """Alaska"""
        self.wcs_url = "https://www.mrlc.gov/geoserver/mrlc_download/NLCD_2016_Land_Cover_AK/wcs"
        self.wcs_timeslice = "2016-01-01T00:00:00.000Z"

    def _wcs_hi(self):
        """Hawaii"""
        self.wcs_url = "https://www.mrlc.gov/geoserver/mrlc_download/NLCD_2001_Land_Cover_HI/wcs"
        self.wcs_timeslice = "2001-01-01T00:00:00.000Z"

    def _wcs_pr(self):
        """Puerto Rico"""
        self.wcs_url = "https://www.mrlc.gov/geoserver/mrlc_download/NLCD_2001_Land_Cover_PR/wcs"
        self.wcs_timeslice = "2001-01-01T00:00:00.000Z"

    def _with_retries(self, description, request, request_attempts=3):
        for attempt in range(1, request_attempts + 1):
            start = time.time()
            try:
                result = request()
                loggy_safe(f"{description} took {time.time() - start:.1f}s")
                return result
            except (ReadTimeout, ConnectionError) as e:
                loggy_safe(f"{description} failed on attempt {attempt} after {time.time() - start:.1f}s: {e}")
                if attempt == request_attempts:
                    raise
                time.sleep(5 * attempt)

    def _validate_response(self, rsp):
        rsp_body = rsp.read()
        rsp_content_type = rsp.info().get("Content-Type", "").split(";", 1)[0].strip().lower()
        loggy_safe(f"Response content type: {rsp_content_type}")

        if "tiff" in rsp_content_type:
            return rsp_body

        # first check for a message about coverage (e.g. "the request bbox is outside of the coverage area")
        normalized_error = re.sub(r"\s+", " ", rsp_body.decode("utf-8", errors="replace")).lower()
        if re.search(r"\b(?:request\s+)?bbox\b.{0,120}\boutside\b.{0,120}\bcoverage\b", normalized_error):
            raise NoCoverageError(normalized_error)
        raise RuntimeError(normalized_error)

    def cycle_services(self):
        """Rather than trying to figure out which region a bbox belongs to, we'll just try all of them!"""
        for service_region in self.service_regions:
            try:
                self.set_service(region=service_region)
                return self.get_geotiff()
            except NoCoverageError as e:
                loggy_safe(f"NoCoverageError: {e}")
                loggy_safe("Trying next region...")
                time.sleep(1)
                continue
            except Exception:
                raise
        raise NoCoverageError("No available region satifies the existing bbox")
