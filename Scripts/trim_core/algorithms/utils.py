from qgis import processing
from qgis.core import *

from shapely.geometry import shape
from trim_db.services import ParcelService

# Output safe for viewing on the frontend!
def loggy_safe(msg):
    if "\n" in msg:
        msg = msg.replace("\n", "\n[_$]")
    msg = f"[_$] {msg}"
    print(msg)


def get_geojson_bbox(geojson_data, as_meters=False):
    """
    Calculate the bounding box for all features in a GeoJSON
    Returns (minx, miny, maxx, maxy)
    """
    # Initialize with the first feature's bounds
    if not geojson_data["features"]:
        raise ValueError("No features found in GeoJSON")

    first_geom = shape(geojson_data["features"][0]["geometry"])
    minx, miny, maxx, maxy = first_geom.bounds

    # Expand bounds to include all other features
    for feature in geojson_data["features"][1:]:
        geom = shape(feature["geometry"])
        feat_minx, feat_miny, feat_maxx, feat_maxy = geom.bounds

        minx = min(minx, feat_minx)
        miny = min(miny, feat_miny)
        maxx = max(maxx, feat_maxx)
        maxy = max(maxy, feat_maxy)

    bbox = (minx, miny, maxx, maxy)

    # default is in degrees (EPSG:4326), need meters for EPSG:5070
    if as_meters:
        transform = QgsCoordinateTransform(
            QgsCoordinateReferenceSystem("EPSG:4326"),
            QgsCoordinateReferenceSystem("EPSG:5070"),
            QgsProject.instance(),
        )
        projected_bbox = transform.transformBoundingBox(QgsRectangle(*bbox))
        bbox = (
            projected_bbox.xMinimum(),
            projected_bbox.yMinimum(),
            projected_bbox.xMaximum(),
            projected_bbox.yMaximum(),
        )
    return bbox


def get_parcel_vertices(scenario_id):
    names_to_vertices = {}
    parcels = ParcelService.get_all(scenario_id=scenario_id)
    for p in parcels:
        p_serialized = p.as_serializable()
        if p_serialized["parcelType"] in ["Air Only"]:  # no air parcels
            continue
        names_to_vertices[p.name] = [(v[1], v[0]) for v in p_serialized["vertices"]]
    return names_to_vertices


class LoggingProcessingFeedback(QgsProcessingFeedback):
    """
    Logging for QGIS processing
    """

    def __init__(self, logger=print):
        self.logger=logger
        super().__init__()

    # def setProgress(self, progress: float):
    #    loggy_safe(f"[PROC_PROGRESS] {progress:.1f}%")

    def pushInfo(self, info: str):
        if info.strip():
            self.logger(f"[PROC_INFO] {info}")

    # def pushConsoleInfo(self, info: str):
    #     loggy_safe(f"[PROC_CONSOLE] {info}")

    def pushCommandInfo(self, info: str):
        self.logger(f"[PROC_COMMAND] {info}")

    def pushWarning(self, warning: str):
        self.logger(f"[PROC_WARNING] {warning}")

    def reportError(self, error: str, fatal: bool = False):
        message = str(error)
        if "SetColorTable() only supported for Byte or UInt16 bands" in message:
            return
        else:
            self.logger(f"[PROC_ERROR] (fatal={fatal}): {message}")

    @staticmethod
    def rasterDiagnostics(layer, name, logger=print):
        if layer is None or not layer.isValid():
            logger(f"{name}: INVALID layer")
            return False

        width, height = layer.width(), layer.height()
        cells = width * height
        logger(
            f"{name}: {width}x{height} pixels ({cells:,} total), "
            f"CRS={layer.crs().authid()}, extent={layer.extent().toString()}, "
            f"cell={layer.rasterUnitsPerPixelX()}x{layer.rasterUnitsPerPixelY()}"
        )

        # A bounded sample helps distinguish an all-NoData raster from one
        # that has data. It is not an exact NoData percentage.
        try:
            stats = layer.dataProvider().bandStatistics(1, QgsRasterBandStats.All, layer.extent(), 100000)
            logger(
                f"{name} sampled stats: valid samples={stats.elementCount}, "
                f"min={stats.minimumValue}, max={stats.maximumValue}"
            )
            if stats.elementCount == 0:
                logger(f"{name}: sample found no valid pixels")
        except Exception as e:
            logger(f"{name}: statistics check failed: {e}")

        if width <= 0 or height <= 0:
            logger(f"{name} is invalid or has zero dimensions")
