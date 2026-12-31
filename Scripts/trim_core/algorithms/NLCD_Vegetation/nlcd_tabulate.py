import os
import pandas as pd
import numpy as np
import json
import traceback

from qgis import processing
from qgis.core import *

from trim_frontend.parcels.utils import handle_parcel_update
from trim_frontend.external_API.helpers import convert_to_geojson
from trim_core.algorithms.NLCD_Vegetation.nlcd_wcs_helper import WCSHelper
from trim_core.algorithms.utils import LoggingProcessingFeedback, get_parcel_vertices, loggy_safe
from trim_db.services import *

DEFAULT_LAND_USE = "Grasses/Herbs"

COVERAGE_WEIGHTS = {
    "HISTO_11": {"TRIM_Water": 1.0},
    "HISTO_12": {"Untilled Soil": 1.0},
    "HISTO_21": {"Grasses/Herbs": 0.9, "Untilled Soil": 0.1},
    "HISTO_22": {"Grasses/Herbs": 0.65, "Untilled Soil": 0.35},
    "HISTO_23": {"Grasses/Herbs": 0.35, "Untilled Soil": 0.65},
    "HISTO_24": {"Grasses/Herbs": 0.1, "Untilled Soil": 0.9},
    "HISTO_31": {"Grasses/Herbs": 0.1, "Untilled Soil": 0.9},
    "HISTO_41": {"Deciduous Forest": 1.0},
    "HISTO_42": {"Coniferous Forest": 1.0},
    "HISTO_43": {"Deciduous Forest": 0.5, "Coniferous Forest": 0.5},
    "HISTO_51": {"Grasses/Herbs": 1.0},
    "HISTO_52": {"Grasses/Herbs": 0.7, "Deciduous Forest": 0.15, "Coniferous Forest": 0.15},
    "HISTO_71": {"Grasses/Herbs": 1.0},
    "HISTO_72": {"Grasses/Herbs": 1.0},
    "HISTO_73": {"Grasses/Herbs": 1.0},
    "HISTO_74": {"Grasses/Herbs": 1.0},
    "HISTO_81": {"Grasses/Herbs": 0.5, "Agriculture (General)": 0.5},
    "HISTO_82": {"Agriculture (General)": 0.3, "Tilled Soil": 0.7},
    "HISTO_90": {  # Woody Wetlands
        "Grasses/Herbs": 0.25,
        "Deciduous Forest": 0.5,
        "Coniferous Forest": 0.25,
    },
    "HISTO_95": {"Grasses/Herbs": 1.0},  # Emergent Herbaceous Wetlands
}

qgs_proc_logging = LoggingProcessingFeedback(logger=loggy_safe)


class NLCDLandUse:
    """
    Automatically determine parcel land use type using qgis zonal histogram

    local_test assumes this dir is mounted in the docker container
    """

    nlcd_fp = os.getcwd()
    histo_cols = list(COVERAGE_WEIGHTS.keys())

    def __init__(self, scenario_id, local_test=False):
        self.scenario_id = scenario_id
        self.local_test = local_test

    def run(self):
        if self.local_test:
            print("RUNNING LOCAL")
            self.nlcd_fp = os.path.realpath(os.path.dirname(__file__))
            parcel_layer = os.path.join(self.nlcd_fp, "taconite.geojson")
            print(f"Using {self.nlcd_fp}")
        else:
            loggy_safe("Getting parcel vertices")
            parcels = get_parcel_vertices(self.scenario_id)
            parcel_layer = convert_to_geojson.GeoJson(parcels).convert_json()

        NLCD_df = self.tabulate(parcel_layer)
        landuse_matrix = self.determine_land_use(NLCD_df)
        landuse_json = self.update_parcels_with_nlcd(NLCD_df, landuse_matrix)

        loggy_safe("Done!")
        return landuse_json

    def tabulate(self, parcel_layer):
        """Download NLCD coverage and return land-cover pixel counts for each parcel"""
        parcels_qgs = QgsVectorLayer(parcel_layer, "parcels", "ogr")

        with open(parcel_layer) as parcels_layer_fh:
            loaded_geojson_data = json.load(parcels_layer_fh)
            nlcd_wcs = WCSHelper(loaded_geojson_data, output_fp=self.nlcd_fp)
            nlcd_raster_tif = nlcd_wcs.cycle_services()

        nlcd_raster_qgs = QgsRasterLayer(nlcd_raster_tif, "NLCD")
        LoggingProcessingFeedback.rasterDiagnostics(nlcd_raster_qgs, "NLCD", logger=loggy_safe)

        loggy_safe("Creating zonal histogram")
        result_zh = processing.run(
            "native:zonalhistogram",
            {
                "INPUT_RASTER": nlcd_raster_tif,
                "RASTER_BAND": 1,
                "INPUT_VECTOR": parcels_qgs,
                "COLUMN_PREFIX": "HISTO_",
                "OUTPUT": "TEMPORARY_OUTPUT",
            },
            feedback=qgs_proc_logging,
        )

        lyr = result_zh["OUTPUT"]
        cols = [f.name() for f in lyr.fields()]
        datagen = ([f[col] for col in cols] for f in lyr.getFeatures())
        df1 = pd.DataFrame.from_records(data=datagen, columns=cols)
        df1 = df1.rename(columns={"title": "ParcelName"}).set_index("ParcelName")

        NLCD_df = pd.DataFrame(columns=["ParcelName", *self.histo_cols])
        NLCD_df = NLCD_df.set_index("ParcelName").add(df1, fill_value=0).reset_index()
        NLCD_df[self.histo_cols] = NLCD_df[self.histo_cols].apply(pd.to_numeric).fillna(0)
        return NLCD_df

    def determine_land_use(self, NLCD_df):
        """
        For each coverage type (HISTO_), divide the pixel counts into TRIM land use "buckets"
        using the weights defined by COVERAGE_WEIGHTS

        Largest value bucket = land use type for that parcel
        Is wetland = HISTO_90 + HISTO_95 takes up >= 0.5 of the given values
        """

        loggy_safe("Determining TRIM land use type for parcels")
        landuse_types = sorted({trim_type for weights in COVERAGE_WEIGHTS.values() for trim_type in weights})
        landuse_matrix = pd.DataFrame(0.0, index=NLCD_df.index, columns=landuse_types)

        total_pixels = NLCD_df[self.histo_cols].sum(axis=1)

        # land use
        for histogram, weights in COVERAGE_WEIGHTS.items():
            histo_col_counts = NLCD_df[histogram]
            for trim_type, weight in weights.items():
                landuse_matrix[trim_type] += histo_col_counts * weight
        landuse_matrix["Land use"] = landuse_matrix[landuse_types].idxmax(axis=1)
        landuse_matrix.loc[total_pixels.eq(0), "Land use"] = DEFAULT_LAND_USE

        # wetland
        wetland_pixels = NLCD_df["HISTO_90"] + NLCD_df["HISTO_95"]
        landuse_matrix["Wetland ratio"] = wetland_pixels.div(total_pixels.where(total_pixels > 0)).fillna(0.0)
        landuse_matrix["Is wetland"] = (
            landuse_matrix["Wetland ratio"].ge(0.5).astype(bool).where(total_pixels > 0, False)
        )

        loggy_safe("Done!")
        return landuse_matrix

    def update_parcels_with_nlcd(self, NLCD_df, landuse_matrix, write_results=False):
        NLCD_df = pd.concat([NLCD_df, landuse_matrix], axis=1)
        print(NLCD_df[["ParcelName", "Land use", "Is wetland"]])

        if write_results:
            df_fp = os.path.join(self.nlcd_fp, "NLCD_TRIM_df.csv")
            print(f"Writing results to {df_fp}")
            NLCD_df.to_csv(df_fp, index=False)

        for index, row in NLCD_df.iterrows():
            loggy_safe(f"Updating for [{row['ParcelName']}]...")
            if not self.local_test:
                self._update_parcel(row)

        landuse_json = NLCD_df.drop(columns=self.histo_cols).set_index("ParcelName").to_dict(orient="index")
        return landuse_json

    def _update_parcel(self, row):
        pcl = ParcelService.get(scenario_id=self.scenario_id, name=row["ParcelName"])
        land_use = row["Land use"]

        if land_use == "TRIM_Water":
            handle_parcel_update(pcl, {"field": "parcelType", "parcelType": "Water & Air"})
        elif land_use is not None:
            handle_parcel_update(pcl, {"field": "landUse", "landUse": land_use})
            handle_parcel_update(pcl, {"field": "hasWetland", "hasWetland": "Yes" if row["Is wetland"] else "No"})
