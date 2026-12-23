""" LATEST MODIFICATION ON 23 December 2026"""
import os
import ezdxf
from num2words import num2words
import re
from shapely.geometry import LineString, Point, Polygon,box
from collections import defaultdict
import numpy as np
from shapely.errors import GEOSException
from shapely import shortest_line
import traceback
import math
import warnings
import time
import logging
import sys
from ezdxf.entities.boundary_paths import LineEdge, ArcEdge, EllipseEdge, SplineEdge, PolylinePath, EdgePath
from shapely.validation import make_valid
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s : %(lineno)d - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
    stream=sys.stdout
)
warnings.filterwarnings("ignore", category=RuntimeWarning)

class Fire_Door_To_Staricase_Lobby:

    def __init__(self, b_id, b_name, f_id, f_name, f_poly, LobbyDictData, FireDoorDict, StairCaseDict, LiftDict, passage_data, spatial_index=None):

        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.Lobby_Dict = LobbyDictData
        self.FD_Dict = FireDoorDict
        self.ST_Dict = StairCaseDict
        self.LFT_Dict = LiftDict
        self.PS_Dict = passage_data
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()

    def PolygonContainPolygon(self, poly1, poly2):
        try:
            return (poly1.contains(poly2)or poly1.touches(poly2)or round(poly1.distance(poly2), 2) == 0.0)
        except Exception:

            logging.error(traceback.format_exc())
            return False

    def check_lobby_passage_firedoor(self, entity_poly, check_direct_fd=False):

        area_id = "None"
        area_name = "None"
        connects_fire_door = False


        for lb_id, lb_poly in self._spatial.records(self.Lobby_Dict, entity_poly, padding=0.5):

            if (entity_poly.contains(lb_poly[1]) or round(entity_poly.distance(lb_poly[1]), 2) <= 0.4 ):
                area_id = lb_id
                area_name = lb_poly[0]

                connects_fire_door = any( self.PolygonContainPolygon(lb_poly[1], fd_poly[1]) for _, fd_poly in self._spatial.records(self.FD_Dict, lb_poly[1]) )

                return area_id, area_name, connects_fire_door

        for ps_id, ps_poly in self._spatial.records(self.PS_Dict, entity_poly, padding=0.5):

            if (entity_poly.contains(ps_poly[1]) or round(entity_poly.distance(ps_poly[1]), 2) <= 0.4 ):
                area_id = ps_id
                area_name = ps_poly[0]

                connects_fire_door = any(self.PolygonContainPolygon(ps_poly[1], fd_poly[1]) for _, fd_poly in self._spatial.records(self.FD_Dict, ps_poly[1]))

                return area_id, area_name, connects_fire_door

        if check_direct_fd:
            connects_fire_door = any( entity_poly.contains(fd_poly[1]) or round(entity_poly.distance(fd_poly[1]), 2) <= 0.2 for _, fd_poly in self._spatial.records(self.FD_Dict, entity_poly, padding=0.3) )

        return area_id, area_name, connects_fire_door

    def get_fd_entrance_lobby_stair_data(self):

        floor_name = self.f_name.lower()

        if "basement" not in floor_name and "cellar" not in floor_name:
            return []

        str_list = []


        for st_id, st_poly in self._spatial.records(self.ST_Dict, self.f_poly):

            if not self.PolygonContainPolygon(self.f_poly, st_poly[1]):
                continue

            area_id, area_name, connects_fire_door = self.check_lobby_passage_firedoor( st_poly[1], check_direct_fd=True )

            str_list.append({
                "BUILDING_ID": self.b_id,
                "BUILDING_NAME": self.b_name,
                "FLOOR_ID": self.f_id,
                "FLOOR_NAME": self.f_name,
                "LOBBY_OR_PASSAGE_ID": area_id,
                "LOBBY_OR_PASSAGE_NAME": area_name,
                "LIFT_OR_STAIRCASE_ID": st_id,
                "LIFT_OR_STAIRCASE_NAME": st_poly[0].replace("\n", " "),
                "LIFT_LOBBY_OR_STAIRCASE_CONNECTS_FIRE_DOOR": "Yes" if connects_fire_door else "No"
            })

        for lt_id, lt_poly in self._spatial.records(self.LFT_Dict, self.f_poly):

            if not self.PolygonContainPolygon(self.f_poly, lt_poly[1]):
                continue

            area_id, area_name, connects_fire_door =  self.check_lobby_passage_firedoor( lt_poly[1], check_direct_fd=False )

            str_list.append({
                "BUILDING_ID": self.b_id,
                "BUILDING_NAME": self.b_name,
                "FLOOR_ID": self.f_id,
                "FLOOR_NAME": self.f_name,
                "LOBBY_OR_PASSAGE_ID": area_id,
                "LOBBY_OR_PASSAGE_NAME": area_name,
                "LIFT_OR_STAIRCASE_ID": lt_id,
                "LIFT_OR_STAIRCASE_NAME": lt_poly[0].replace("\n", " "),
                "LIFT_LOBBY_OR_STAIRCASE_CONNECTS_FIRE_DOOR": "Yes" if connects_fire_door else "No"
            })

        return str_list

class _IntermediatePumpIndex:
    """Ordered spatial lookups for fire-tower access to intermediate pumps in one DXF."""

    PUMP_LABELS = ("intermediatefiretank", "intermediatefiresump",
                   "intermediatepumproom", "intermediatefiretanksump")

    def __init__(self):
        self._layers = {}

    def nearby(self, layer, data, shape, keywords=()):
        if not data or shape is None or shape.is_empty:
            return
        if layer not in self._layers:
            from shapely.strtree import STRtree
            entries = []
            for key, value in data.items():
                if layer == "walls" and len(value) < 2:
                    continue
                if keywords:
                    name = str(value[0]).lower().replace(" ", "")
                    if not any(word in name for word in keywords):
                        continue
                entries.append((key, value))
            self._layers[layer] = entries, STRtree([value[1] for _, value in entries])

        entries, tree = self._layers[layer]
        if not entries:
            return
        # Keep candidates just outside the outline: a gap below 0.005 may round
        # to zero. PolygonContainPolygon remains the final test for every match.
        left, bottom, right, top = shape.bounds
        bounds = box(left - 0.01, bottom - 0.01, right + 0.01, top + 0.01)
        for pos in sorted(tree.query(bounds)):
            yield entries[pos]


class FireTower_IntermediatePump_Data:
    def __init__(self, b_id, b_name, f_id, f_name, f_poly,
                 FirewallDict,FireTowerDict,FireCommandDict,FFI_DictSitePlan,passage_data,FireDoorDict,LobbyDictData,
                 intermediate_index=None):

        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.FW_Dict = FirewallDict
        self.FT_Dict = FireTowerDict
        self.FCC_Dict = FireCommandDict
        self.FFI_Dict = FFI_DictSitePlan
        self.Ps_Dict = passage_data
        self.FD_Dict = FireDoorDict
        self.LB_Dict = LobbyDictData
        self._index = intermediate_index if intermediate_index is not None else _IntermediatePumpIndex()
        self._walls = None
        self._door_spaces = {}

    def PolygonContainPolygon(self, poly1, poly2):
        try:
            return (poly1.contains(poly2)or poly1.touches(poly2)or round(poly1.distance(poly2), 2) == 0.0)
        except Exception:

            logging.error(traceback.format_exc())
            return False

    def _floor_walls(self):
        if self._walls is None:
            self._walls = [
                wall[1] for _, wall in self._index.nearby("walls", self.FW_Dict, self.f_poly)
                if self.PolygonContainPolygon(self.f_poly, wall[1])
            ]
        return self._walls

    def _spaces_at_door(self, layer, spaces, door_id, door):
        key = (layer, door_id)
        if key not in self._door_spaces:
            self._door_spaces[key] = [
                (space_id, space[0])
                for space_id, space in self._index.nearby(layer, spaces, door)
                if self.PolygonContainPolygon(space[1], door)
            ]
        return self._door_spaces[key]

    def _access_links(self, item_id, item, *, tower):
        # A pump keeps every access type. Each tower door uses the first available
        # type in passage, lobby, door order, including all matches of that type.
        seen = set()
        for door_id, door in self._index.nearby("doors", self.FD_Dict, item[1]):
            if not self.PolygonContainPolygon(item[1], door[1]):
                continue
            passages = self._spaces_at_door("passages", self.Ps_Dict, door_id, door[1])
            if tower and passages:
                links = passages
            else:
                lobbies = self._spaces_at_door("lobbies", self.LB_Dict, door_id, door[1])
                if tower:
                    links = lobbies or [(door_id, door[0])]
                else:
                    links = passages + lobbies + [(door_id, door[0])]
            for access_id, label in links:
                key = (access_id, label)
                if key not in seen:
                    seen.add(key)
                    yield [item_id, item[0], access_id, label]

    def pump_inside_fw(self):
        pump_list = []
        try:
            # Filter labels once per drawing and check floor membership once per pump.
            pumps = [
                (pump_id, pump) for pump_id, pump in self._index.nearby(
                    "pumps", self.FFI_Dict, self.f_poly, _IntermediatePumpIndex.PUMP_LABELS)
                if self.PolygonContainPolygon(self.f_poly, pump[1])
            ]
            if not pumps:
                return pump_list

            processed = set()
            for wall in self._floor_walls():
                fft_found = None
                for pump_id, pump in pumps:
                    if pump_id in processed or not self.PolygonContainPolygon(wall, pump[1]):
                        continue
                    # FFT must match the wall, even when it lies outside the floor.
                    if fft_found is None:
                        fft_found = any(
                            self.PolygonContainPolygon(wall, fft[1])
                            for _, fft in self._index.nearby("fft", self.FFI_Dict, wall, ("fft",))
                        )
                    if not fft_found:
                        break
                    processed.add(pump_id)
                    pump_list.extend(self._access_links(pump_id, pump, tower=False))
                if len(processed) == len(pumps):
                    break
        except Exception:
            logging.error(traceback.format_exc())
        return pump_list

    def ft_inside_fw(self):
        ft_list = []
        try:
            processed = set()
            for wall in self._floor_walls():
                for ft_id, tower in self._index.nearby("towers", self.FT_Dict, wall):
                    if ft_id in processed or not self.PolygonContainPolygon(wall, tower[1]):
                        continue
                    processed.add(ft_id)
                    ft_list.extend(self._access_links(ft_id, tower, tower=True))
        except Exception as e:
            print(f"Error in ft_inside_fw: {e}")
        return ft_list

    def get_FireTower_Touches_Pump_Data(self):
        FT_List = []
        try:
            FD_Data_With_Pump = self.pump_inside_fw()
            if not FD_Data_With_Pump:
                return FT_List

            # Join by access ID without reordering the pumps or the matching towers.
            towers_by_access = defaultdict(list)
            for ft_data in self.ft_inside_fw():
                if ft_data[2] is not None:
                    towers_by_access[ft_data[2]].append(ft_data)
            if not towers_by_access:
                return FT_List

            for pump_data in FD_Data_With_Pump:
                pump_id = pump_data[0]
                pump_name = pump_data[1].replace("\n"," ")
                p_pass_id = pump_data[2]
                p_pass_name = pump_data[3].replace("\n"," ")

                if p_pass_id is None:
                    continue

                for ft_data in towers_by_access.get(p_pass_id, ()):
                    ft_id = ft_data[0]
                    ft_name = ft_data[1]
                    connected_dict = {
                        "BUILDING_ID": self.b_id,
                        "BUILDING_NAME": self.b_name,
                        "FLOOR_ID": self.f_id,
                        "FLOOR_NAME": self.f_name,
                        "FIRE_TOWER_ID": ft_id,
                        "FIRE_TOWER_NAME": ft_name,
                        "INTERMEDIATE_PUMP_ID": pump_id,
                        "INTERMEDIATE_PUMP_NAME": pump_name,
                        "PASSAGE_OR_LOBBY_OR_FIRE_DOOR_ID": p_pass_id,
                        "PASSAGE_OR_LOBBY_OR_FIRE_DOOR_NAME": p_pass_name,
                        "FIRE_TOWER_DIRECT_ACCESS_TO_INTERMEDIATE_FIRE_PUMP":"Yes"
                    }
                    if connected_dict not in FT_List:
                        FT_List.append(connected_dict)
        except Exception:
            logging.error(traceback.format_exc())
        return FT_List


class Refuse_Chute_Checks:

    def __init__(self, b_id, b_name, f_id, f_name, f_poly,
                 FireTowerlDict,FireDoorDict,StairCaseDict,FFI_DictSitePlan, spatial_index=None):

        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.FireTowerlDict = FireTowerlDict
        self.FireDoorDict = FireDoorDict
        self.StaircaseDict = StairCaseDict
        self.FFI_Data = FFI_DictSitePlan
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()

    def PolygonContainPolygon(self, poly1, poly2):
        try:
            return (poly1.contains(poly2) or round(poly1.distance(poly2), 1) == 0.0)
        except Exception:
            logging.error(traceback.format_exc())
            return False
    def _floor_chutes(self):
        for _, value in self._spatial.records(self.FFI_Data, self.f_poly):
            if self.PolygonContainPolygon(poly1=self.f_poly, poly2=value[1]):
                if value[0].lower().replace(" ", "") in ("refusechute", "garbagechute", "trashchute"):
                    yield value[1]

    def fire_tower_contains_data(self, fire_tower_poly, chutes=None):
        if chutes is None:
            chutes = list(self._floor_chutes())
        if not chutes:
            return []
        exit_data = []
        added_ids = set()  # We will use this to ensure we don't add duplicate doors/stairs

        # Helper function to add items without creating duplicates
        def add_to_exits(item_id, item_info, item_poly):
            if item_id not in added_ids:
                exit_data.append([item_id, item_info, item_poly])
                added_ids.add(item_id)

        # ---------------------------------------------------------
        # STEP 1: Categorize all elements (Inside vs. Outside)
        #         AND Filter by Current Floor (self.f_poly)
        # ---------------------------------------------------------
        inside_doors = []
        all_doors = []

        for fd_id, fd_poly in self._spatial.records(self.FireDoorDict, self.f_poly):
            # FLOOR CHECK: Ensure the fire door belongs to the current floor
            if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=fd_poly[1]):
                continue

            all_doors.append((fd_id, fd_poly[0], fd_poly[1]))
            if self.PolygonContainPolygon(poly1=fire_tower_poly, poly2=fd_poly[1]):
                inside_doors.append((fd_id, fd_poly[0], fd_poly[1]))

        inside_stairs = []
        outside_stairs = []

        for st_id, st_poly in self._spatial.records(self.StaircaseDict, self.f_poly):
            # FLOOR CHECK: Ensure the staircase belongs to the current floor
            if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=st_poly[1]):
                continue

            if self.PolygonContainPolygon(poly1=fire_tower_poly, poly2=st_poly[1]):
                inside_stairs.append((st_id, st_poly[0], st_poly[1]))
            else:
                # FIX 1: Verify it doesn't belong to ANY OTHER fire tower on this floor
                inside_another_tower = False
                for ft_id, ft_p in self._spatial.records(self.FireTowerlDict, self.f_poly):
                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=ft_p[1]):
                        if self.PolygonContainPolygon(poly1=ft_p[1], poly2=st_poly[1]):
                            inside_another_tower = True
                            break

                # Only track as a freestanding outside stair if it's truly outside all towers
                if not inside_another_tower:
                    outside_stairs.append((st_id, st_poly[0], st_poly[1]))

        # ---------------------------------------------------------
        # STEP 2: Handle elements INSIDE the Fire Tower
        # ---------------------------------------------------------
        if inside_stairs and inside_doors:
            doors_not_touching_stair = []
            doors_touching_stair = []

            # Check which inside doors touch which inside stairs
            for fd_id, fd_info, fd_polygon in inside_doors:
                touches = False
                for st_id, st_info, st_polygon in inside_stairs:
                    if self.PolygonContainPolygon(poly1=st_polygon, poly2=fd_polygon):
                        touches = True
                        break

                if touches:
                    doors_touching_stair.append((fd_id, fd_info, fd_polygon))
                else:
                    doors_not_touching_stair.append((fd_id, fd_info, fd_polygon))

            # Apply your rule:
            # Return doors NOT touching stairs. If none exist, return doors TOUCHING stairs.
            if doors_not_touching_stair:
                for door in doors_not_touching_stair:
                    add_to_exits(door[0], door[1], door[2])
            else:
                for door in doors_touching_stair:
                    add_to_exits(door[0], door[1], door[2])

        elif inside_doors:
            # If there are only doors inside and no stairs, just add the doors
            for door in inside_doors:
                add_to_exits(door[0], door[1], door[2])

        elif inside_stairs:
            # If there are only stairs inside and no doors, just add the stairs
            for stair in inside_stairs:
                add_to_exits(stair[0], stair[1], stair[2])

        # ---------------------------------------------------------
        # STEP 3: Handle Staircases OUTSIDE the Fire Tower
        # ---------------------------------------------------------
        for st_id, st_info, st_polygon in outside_stairs:
            touches_any_door = False
            touching_doors_for_this_stair = []

            # Check against ALL doors on this floor to see if this outside stair touches one
            for fd_id, fd_info, fd_polygon in all_doors:
                if self.PolygonContainPolygon(poly1=st_polygon, poly2=fd_polygon):
                    touches_any_door = True
                    touching_doors_for_this_stair.append((fd_id, fd_info, fd_polygon))

            if touches_any_door:
                # Rule: If it touches a fire door, return that fire door
                for door in touching_doors_for_this_stair:
                    add_to_exits(door[0], door[1], door[2])
            else:
                # Rule: If the staircase does NOT touch any door, return the staircase details
                add_to_exits(st_id, st_info, st_polygon)

        # ---------------------------------------------------------
        # STEP 4: Process Refuse Chutes
        # ---------------------------------------------------------
        result = []

        for chute_polygon in chutes:
            min_exit = None
            min_distance = float("inf")

            for exit_info in exit_data:
                distance = round(exit_info[2].distance(chute_polygon), 2)

                if distance < min_distance:
                    min_distance = distance
                    min_exit = [exit_info[0], exit_info[1], distance]

            if min_exit:
                result.append(min_exit)

        return result


    def get_refuse_chutes_data(self):
        garbage_chutes_data = []
        # seen_exits = set()  # FIX 2: Track processed exits across this floor

        chutes = None
        for ft_id, ft_poly in self._spatial.records(self.FireTowerlDict, self.f_poly):

            # Fire wall should be inside floor
            if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=ft_poly[1]):
                continue

            if chutes is None:
                chutes = list(self._floor_chutes())
                if not chutes:
                    break
            chutes_distance = self.fire_tower_contains_data(ft_poly[1], chutes)

            for Id_name_dis in chutes_distance:
                exit_id = Id_name_dis[0]

                # Skip if this exit was already calculated and added on this floor
                # if exit_id in seen_exits:
                #     continue
                # seen_exits.add(exit_id)

                gc_dict = {
                    "BUILDING_ID": self.b_id,
                    "BUILDING_NAME": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_NAME": self.f_name,
                    "FIRE_WALL_ID": ft_id,
                    "FIRE_WALL_NAME": ft_poly[0],
                    "EXIT_ID": exit_id,
                    "EXIT_NAME": Id_name_dis[1],
                    "DISTANCE_EXITS_TO_GARBAGE_CHUTES": str(Id_name_dis[2])
                }

                garbage_chutes_data.append(gc_dict)

        return garbage_chutes_data

class FireTowerChecks:

    def __init__(self, b_id, b_name, f_id, f_name, f_poly,
                 FireTower_Data, Lobby_data, FFI_Daata,FireShaft_Dict,StairCaseDict,WindowDict, spatial_index=None):

        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.FireTowerDict = FireTower_Data
        self.Looby_data = Lobby_data
        self.FFI_data = FFI_Daata
        self.FShaft_data = FireShaft_Dict
        self.ST_Case_data = StairCaseDict
        self.Wd_data = WindowDict
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()

    def PolygonContainPolygon(self, poly1, poly2):
        try:
            return (poly1.contains(poly2) or round(poly1.distance(poly2), 1) == 0.0)
        except Exception:
            logging.error(traceback.format_exc())
            return False

    def PolygonContainPoint(self,poly, point):
        try:
            return poly.contains(point) or round( poly.distance(point), 1) == 0.0
        except Exception:
            logging.error(traceback.print_exc())

    def Full_name(self,ffi_label):
        if ffi_label == "fhc":
            return "Fire Hydrant Cabinet"
        elif ffi_label == "ftbs":
            return "Fire Man Talk Backs System"
        elif ffi_label == "floorplanwithstairwaymarkings":
            return "Floor Plan With Stairway Markings"



    def firetower_touches_mcp(self, ft_polygon):
        for ffi_id, ffi_poly in self._spatial.records(self.FFI_data, ft_polygon, padding=0.6):
            ffi_name = ffi_poly[0]
            ffi_polygon = ffi_poly[1]

            ffi_label = ffi_name.lower().replace(" ", "")

            if "mcp" not in ffi_label:
                continue

            if ft_polygon.contains(ffi_polygon):
                return "No"

            distance = round(ft_polygon.distance(ffi_polygon), 2)
            if distance <= 0.5:
                return "Yes"

        return None

    def firetower_contains_electrical_shaft(self,ft_polygon):

        for fshaft_id, fshaft_poly in self._spatial.records(self.FShaft_data, ft_polygon):

            fshaft_name = fshaft_poly[0]
            fshaft_polygon = fshaft_poly[1]

            fshaft_label = fshaft_name.lower().replace(" ", "")
            if ft_polygon.contains(fshaft_polygon):
                if "electricallshaft"  in fshaft_label or "electricalshaft"  in fshaft_label:
                    return fshaft_name

        return None


    def firetower_contains_perssurization_shaft_or_window(self, ft_polygon):
        for wd_id, wd_poly in self._spatial.records(self.Wd_data, ft_polygon):
            window_name = wd_poly[0]
            window_polygon = wd_poly[1]
            window_label = window_name.lower().replace(" ", "")

            if ft_polygon.contains(window_polygon):
                if "w" in window_label:
                    return window_name


        for fshaft_id, fshaft_poly in self._spatial.records(self.FShaft_data, ft_polygon):
            fshaft_name = fshaft_poly[0]
            fshaft_polygon = fshaft_poly[1]
            fshaft_label = fshaft_name.lower().replace(" ", "")

            if ft_polygon.contains(fshaft_polygon):
                if "lobbypressurizationshaft" in fshaft_label:
                    return fshaft_name


        return None


    def get_firetower_data(self):

        result_lst = []

        for ft_id, ft_poly in self._spatial.records(self.FireTowerDict, self.f_poly):

            ft_polygon = ft_poly[1]


            if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=ft_polygon):
                continue



            mcp_name = self.firetower_touches_mcp(ft_polygon)
            Fire_Shaft_d = self.firetower_contains_electrical_shaft(ft_polygon)
            lobby_Shaft_or_window = self.firetower_contains_perssurization_shaft_or_window(ft_polygon)

            for lobby_id, lobby_poly in self._spatial.records(self.Looby_data, ft_polygon):

                lobby_polygon = lobby_poly[1]


                if self.PolygonContainPolygon(poly1=ft_polygon,poly2=lobby_polygon):
                    for ffi_id, ffi_poly in self._spatial.records(self.FFI_data, lobby_polygon):

                        # ffi_name = ffi_poly[0].replace("\n", " ")

                        ffi_point = ffi_poly[1]

                        ffi_label = ffi_poly[0].lower().replace(" ", "")
                        if self.PolygonContainPoint(poly=lobby_polygon, point=ffi_point):

                            if "fhc" in ffi_label or "floorplanwithstairwaymarkings" in ffi_label or "ftbs" in ffi_label:

                                Full_name = self.Full_name(ffi_label)
                                result_dict = {
                                    "BUILDING_ID": self.b_id,
                                    "BUILDING_NAME": self.b_name,
                                    "FLOOR_ID": self.f_id,
                                    "FLOOR_NAME": self.f_name,
                                    "FIRE_TOWER_ID": ft_id,
                                    "FIRE_TOWER_NAME": ft_poly[0],
                                    "LOBBY_ID": lobby_id,
                                    "LOBBY_NAME": lobby_poly[0],
                                    "LOBBY_DATA_ID": ffi_id,
                                    "LOBBY_DATA_LABEL": ffi_poly[0],
                                    "LOBBY_DATA_NAME": Full_name,
                                    "FIRE_TOWER_TOUCHES_MCP_HOOTER":"None" if mcp_name in [None, "null"] else mcp_name,
                                    "FIRE_TOWER_CONTAINS_ELECTRICAL_SHAFT": "Yes" if Fire_Shaft_d else "No",
                                    "FIRE_TOWER_CONTAINS_LOBBY_PRESSURIZATION_SHAFT_OR_WINDOW": "Yes" if lobby_Shaft_or_window else "No"
                                }

                                result_lst.append(result_dict)

        return result_lst



    def get_staircase_pre_shaft(self):

        List_Data = []

        for st_id, st_poly in self._spatial.records(self.ST_Case_data, self.f_poly):

            if self.PolygonContainPolygon(poly1=self.f_poly, poly2=st_poly[1]):



                for sps_id, sps_poly in self._spatial.records(self.FShaft_data, self.f_poly):

                    P_shaft_name = sps_poly[0].lower().replace(" ", "")
                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=sps_poly[1]):
                        if "staircasepressurization" in P_shaft_name:

                            distances = round(st_poly[1].distance(sps_poly[1]), 2)

                            if (st_poly[1].contains(sps_poly[1]) or distances <= 0.5):
                                Dicts_Data = {
                                    "BUILDING_ID": self.b_id,
                                    "BUILDING_NAME": self.b_name,
                                    "FLOOR_ID": self.f_id,
                                    "FLOOR_NAME": self.f_name,
                                    "STAIRCASE_ID": st_id,
                                    "STAIRCASE_NAME": st_poly[0],
                                    "STAIRCASE_PERSSURIZATION_SHAFT_ID": sps_id,
                                    "STAIRCASE_PERSSURIZATION_SHAFT_NAME": sps_poly[0]
                                }
                                List_Data.append(Dicts_Data)
                                break

        return List_Data

class FireWallContainData:
    def __init__(self, b_id, b_name, f_id, f_name, f_poly,
                 FireWall_Data, AccessoryUseData, FireTowerData,
                 FireFigthingingInstallationDict, FireCommandDict,
                 FireShaftDict,Fw_Hatch_dict,Room_Dict, spatial_index=None):

        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.FireWall_Dict = FireWall_Data
        self.AccessoryUseDict = AccessoryUseData
        self.FireTowerDict = FireTowerData
        self.FFI_Dict = FireFigthingingInstallationDict
        self.FCAND_Dict = FireCommandDict
        self.FShaft_Dict = FireShaftDict
        self.FireWall_Hatch_Dict = Fw_Hatch_dict
        self.Room_Dict = Room_Dict
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()

    def floor_contains_Data(self):
        FireTowerList = []
        FireWallList = []
        AccessoryList = []
        FFIList = []
        FCAND_List = []
        FShaft_List = []
        Room_List =[]

        # -------- FIRE TOWER --------
        for FireTower_ID, FireTower_Poly in self._spatial.records(self.FireTowerDict, self.f_poly):
            if (self.f_poly.contains(FireTower_Poly[1]) or
                    self.f_poly.touches(FireTower_Poly[1]) or
                    round(self.f_poly.distance(FireTower_Poly[1]), 2) == 0.0):
                FireTowerList.append((FireTower_ID, FireTower_Poly))

        # -------- FIRE WALL --------
        for FW_ID, FireW_Poly in self._spatial.records(self.FireWall_Dict, self.f_poly):
            if (self.f_poly.contains(FireW_Poly[1]) or
                    self.f_poly.touches(FireW_Poly[1]) or
                    round(self.f_poly.distance(FireW_Poly[1]), 2) == 0.0):
                FireWallList.append((FW_ID, FireW_Poly))

        # -------- ACCESSORY (DG Generater room /ELECTRICAL ROOMS) --------
        for Access_ID, Access_Poly in self._spatial.records(self.AccessoryUseDict, self.f_poly):
            Acess_text = Access_Poly[0].replace("\n", " ")
            Acess_text_lower = Access_Poly[0].lower().replace(" ", "")
            if any(text in Acess_text_lower for text in
                   ["dgsetroom", "dgroom", "firepumproom", "firepumpsroom",
                    "deiselgeneratedrooms", "deiselgeneratedroom","electricalrooms", "electricalroom",
                    "battery","ht","lt","transformer","switchgear","ups","fuelstorage"]):

                if (self.f_poly.contains(Access_Poly[1]) or
                        self.f_poly.touches(Access_Poly[1]) or
                        round(self.f_poly.distance(Access_Poly[1]), 2) == 0.0):
                    Access_Poly = (Acess_text, *Access_Poly[1:])
                    AccessoryList.append((Access_ID, Access_Poly))

        # -------- Fire Fighting Installation (Garbage Chute) --------
        for FFI_ID, FFI_Poly in self._spatial.records(self.FFI_Dict, self.f_poly):
            FFI_text = FFI_Poly[0].lower().replace(" ", "")
            if any(text in FFI_text for text in ["garbagechute", "gc"]):
                if (self.f_poly.contains(FFI_Poly[1]) or
                        self.f_poly.touches(FFI_Poly[1]) or
                        round(self.f_poly.distance(FFI_Poly[1]), 2) == 0.0):
                    FFIList.append((FFI_ID, FFI_Poly))

        # -------- FIRE COMMAND CENTER --------
        for FCAND_ID, FCAND_Poly in self._spatial.records(self.FCAND_Dict, self.f_poly):
            if (self.f_poly.contains(FCAND_Poly[1]) or
                    self.f_poly.touches(FCAND_Poly[1]) or
                    round(self.f_poly.distance(FCAND_Poly[1]), 2) == 0.0):
                FCAND_List.append((FCAND_ID, FCAND_Poly))

        # -------- FIRE SHAFT (PLUMBING SHAFT AND ELECTRICAL SHAFT)--------
        for FShaft_ID, FShaft_Poly in self._spatial.records(self.FShaft_Dict, self.f_poly):
            FShaft_text = FShaft_Poly[0].lower().replace(" ", "").replace("\n", "")
            if any(text in FShaft_text for text in
                   ["electricalshafts", "electricalshaft",
                    "plumbingshafts", "plumbingshaft"]):

                if (self.f_poly.contains(FShaft_Poly[1]) or
                        self.f_poly.touches(FShaft_Poly[1]) or
                        round(self.f_poly.distance(FShaft_Poly[1]), 2) == 0.0):
                    FShaft_List.append((FShaft_ID, FShaft_Poly))

        # --------ROOM (Battery, HT/LT, Transformer,Switchgear, UPS,Fuel Storage)------
        for Room_ID, Room_Poly in self._spatial.records(self.Room_Dict, self.f_poly):
            Room_text = Room_Poly[0].replace("\n", " ")
            Room_text_lower = Room_text.lower().replace(" ", "")
            # if any(text in Room_text_lower for text in
            #        ["battery","ht","lt","transformer","switchgear","ups","fuelstorage"]):
            Room_text_lower = Room_text.lower()

            if any(text in Room_text_lower for text in
                   ["battery", "transformer", "switchgear", "ups", "fuel storage"]) or \
                    any(text in Room_text_lower.replace("/", " ").split()
                        for text in ["ht", "lt"]):

                if (self.f_poly.contains(Room_Poly[1]) or
                        self.f_poly.touches(Room_Poly[1]) or
                        round(self.f_poly.distance(Room_Poly[1]), 2) == 0.0):
                    Room_Poly = (Room_text, *Room_Poly[1:])
                    Room_List.append((Room_ID, Room_Poly))

        # Only return list when FireWallList is not empty
        if (FireWallList != [] and
                (FireTowerList or AccessoryList or FFIList or FCAND_List or FShaft_List or Room_List)):
            return [FireTowerList, FireWallList, AccessoryList,
                    FFIList, FCAND_List, FShaft_List, Room_List]

        return None

    def get_FireWall_Contains_Data(self):

        FireWall_Data = []
        FWall_Data = self.floor_contains_Data()

        # SAFETY: if None → return empty list
        if not FWall_Data:
            return []

        # SAFETY: always extract lists
        FireTowerList = FWall_Data[0] if len(FWall_Data) > 0 else []
        FireWallList = FWall_Data[1] if len(FWall_Data) > 1 else []
        AccessList = FWall_Data[2] if len(FWall_Data) > 2 else []
        FFIList = FWall_Data[3] if len(FWall_Data) > 3 else []
        FCAND_List = FWall_Data[4] if len(FWall_Data) > 4 else []
        FShaft_List = FWall_Data[5] if len(FWall_Data) > 5 else []
        Room_List =FWall_Data[6] if len(FWall_Data) > 6 else []

        # ---------------- FIRE TOWER ----------------
        if FireTowerList and FireWallList:
            for FireTower_ID, FireT_Poly in FireTowerList:
                firewall_has_FireTower = "No"
                FireW_ID = "None"
                FireW_Name = "None"

                for FireWall_ID, FireW_Poly in FireWallList:
                    if FireW_Poly[1].contains(FireT_Poly[1]) or FireW_Poly[1].touches(FireT_Poly[1]) or round(FireW_Poly[1].distance(FireT_Poly[1]),2)==0.0:
                        FireW_ID = FireWall_ID
                        FireW_Name = FireW_Poly[0]
                        firewall_has_FireTower = "Yes"

                FireWall_Data.append({
                    "BUILDING_ID": self.b_id,
                    "BUILDING_LABEL": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_NAME": self.f_name,
                    "FIREWALL_ID": FireW_ID,
                    "FIREWALL_LABEL": FireW_Name,
                    "FIREWALL_ENTITY": FireT_Poly[0],
                    "FIREWALL_CONTAINS_ENTITY": firewall_has_FireTower
                })

        # -------- ACCESSORY (DG Generater room /ELECTRICAL ROOMS) --------
        if FireWallList and AccessList:
            for Access_ID, Access_Poly in AccessList:
                firewall_has_Access = "No"
                FireW_ID = "None"
                FireW_Name = "None"

                for FireWall_ID, FireW_Poly in FireWallList:
                    if FireW_Poly[1].contains(Access_Poly[1]):
                        FireW_ID = FireWall_ID
                        FireW_Name = FireW_Poly[0]
                        firewall_has_Access = "Yes"

                FireWall_Data.append({
                    "BUILDING_ID": self.b_id,
                    "BUILDING_LABEL": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_NAME": self.f_name,
                    "FIREWALL_ID": FireW_ID,
                    "FIREWALL_LABEL": FireW_Name,
                    "FIREWALL_ENTITY": Access_Poly[0],
                    "FIREWALL_CONTAINS_ENTITY": firewall_has_Access,

                })

        # -------- Fire Fighting Installation (Garbage Chute) --------
        if FireWallList and FFIList:
            for FFI_ID, FFI_Poly in FFIList:
                firewall_has_GC = "No"
                FireW_ID = "None"
                FireW_Name = "None"

                for FireWall_ID, FireW_Poly in FireWallList:
                    if FireW_Poly[1].contains(FFI_Poly[1]):
                        FireW_ID = FireWall_ID
                        FireW_Name = FireW_Poly[0]
                        firewall_has_GC = "Yes"

                FireWall_Data.append({
                    "BUILDING_ID": self.b_id,
                    "BUILDING_LABEL": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_NAME": self.f_name,
                    "FIREWALL_ID": FireW_ID,
                    "FIREWALL_LABEL": FireW_Name,
                    "FIREWALL_ENTITY": FFI_Poly[0],
                    "FIREWALL_CONTAINS_ENTITY": firewall_has_GC,

                })

        # ---------------- FIRE COMMAND CENTER ----------------
        if FireWallList and FCAND_List:
            for FCAND_ID, FCAND_Poly in FCAND_List:
                firewall_has_FCAND = "No"
                FireW_ID = "None"
                FireW_Name = "None"

                for FireWall_ID, FireW_Poly in FireWallList:
                    if FireW_Poly[1].contains(FCAND_Poly[1]):
                        FireW_ID = FireWall_ID
                        FireW_Name = FireW_Poly[0]
                        firewall_has_FCAND = "Yes"

                FireWall_Data.append({
                    "BUILDING_ID": self.b_id,
                    "BUILDING_LABEL": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_NAME": self.f_name,
                    "FIREWALL_ID": FireW_ID,
                    "FIREWALL_LABEL": FireW_Name,
                    "FIREWALL_ENTITY": FCAND_Poly[0],
                    "FIREWALL_CONTAINS_ENTITY": firewall_has_FCAND

                })

        # ---------------- FIRE SHAFT ----------------
        if FireWallList and FShaft_List:
            for FShaft_ID, FShaft_Poly in FShaft_List:
                firewall_has_FShaft = "No"
                FireW_ID = "None"
                FireW_Name = "None"

                for FireWall_ID, FireW_Poly in FireWallList:
                    if FireW_Poly[1].contains(FShaft_Poly[1]):
                        FireW_ID = FireWall_ID
                        FireW_Name = FireW_Poly[0]
                        firewall_has_FShaft = "Yes"

                FireWall_Data.append({
                    "BUILDING_ID": self.b_id,
                    "BUILDING_LABEL": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_NAME": self.f_name,
                    "FIREWALL_ID": FireW_ID,
                    "FIREWALL_LABEL": FireW_Name,
                    "FIREWALL_ENTITY": FShaft_Poly[0],
                    "FIREWALL_CONTAINS_ENTITY": firewall_has_FShaft

                })

        #---------------- ROOM ((Battery, HT/LT, Transformer,Switchgear, UPS,Fuel Storage)------
        if FireWallList and Room_List:
            for Room_ID, Room_Poly in Room_List:
                firewall_has_Room = "No"
                FireW_ID = "None"
                FireW_Name = "None"

                for FireWall_ID, FireW_Poly in FireWallList:
                    if FireW_Poly[1].contains(Room_Poly[1]):
                        FireW_ID = FireWall_ID
                        FireW_Name = FireW_Poly[0]
                        firewall_has_Room = "Yes"

                FireWall_Data.append({
                    "BUILDING_ID": self.b_id,
                    "BUILDING_LABEL": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_NAME": self.f_name,
                    "FIREWALL_ID": FireW_ID,
                    "FIREWALL_LABEL": FireW_Name,
                    "FIREWALL_ENTITY": Room_Poly[0],
                    "FIREWALL_CONTAINS_ENTITY": firewall_has_Room

                })

        return FireWall_Data

    def get_FireWall_Hatch_Count(self):
        """
        Count number of FireWall polygons inside the current floor polygon (self.f_poly)
        and count number of Hatching in every floor
        """
        FireWall_Count = []

        poly_count = 0

        hatch_count = 0
        for FW_ID, FW_data in self._spatial.records(self.FireWall_Hatch_Dict[0], self.f_poly, column="polygon"):
            FW_poly = FW_data['polygon']
            if self.f_poly.contains(FW_poly):
                poly_count += 1

        for FW_hatch_ID, FW_hatch_poly in self._spatial.records(self.FireWall_Hatch_Dict[1], self.f_poly, column=None):

            if self.f_poly.contains(FW_hatch_poly):
                hatch_count += 1

        FireWall_Count.append({
            "BUILDING_ID": self.b_id,
            "BUILDING_LABEL": self.b_name,
            "FLOOR_ID": self.f_id,
            "FLOOR_NAME": self.f_name,
            "TOTAL_FIREWALL": str(poly_count),
            "TOTAL_HATCH_FIREWALL": str(hatch_count)
        })

        return FireWall_Count

class check_fd_inorout:

    def __init__(self, b_id,b_name,f_id,f_name,f_poly,Fd_Dict, spatial_index=None):
        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.Fd_Dict = Fd_Dict
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()

    def checkString4AlphaDigits(self,nameOfFloor: str):

        nameOfFloor = nameOfFloor.upper()

        word2RemoveList = ['|', 'TYPICAL', 'FLOOR', 'PLAN']

        pIndex = nameOfFloor.find("|")

        if pIndex > -1:

            nameOfFloor = nameOfFloor[pIndex:].upper()

        for word2Remove in word2RemoveList:

            nameOfFloor = nameOfFloor.replace(word2Remove, "")

        # nameOfFloor_Check = re.sub(r'|\s|\t|\,|\-|\*|', '', nameOfFloor)

        nameOfFloor_Check = re.sub(r'[\s\t,\-*]', '', nameOfFloor)

        isAlpha = nameOfFloor_Check.isalpha()  # check if string is only alpha a-z

        isAlphaNum = nameOfFloor_Check.isalnum()  # check if string has digits and alpha

        isDigits = nameOfFloor_Check.isnumeric()  # only digits

        # print("check str",nameOfFloor_Check )
        # print ("  Alpha, isAlphaNum, has Digits ", isAlpha, isAlphaNum, isDigits)

        if (isDigits and isAlphaNum and not (isAlpha)):

            return "DIGITS"

        elif ((isAlpha and isAlphaNum) and not (isDigits)):

            return "ONLYTEXT"

        elif (isAlphaNum and not (isDigits and isAlpha)):

            return "ALPHANUM"
        else:

            logging.warning("unknown, default to ALPHA ")

            return "ONLYTEXT"

    def determineFloorNumbers(self,nameOfFloor: str):

        retVal = []

        # check if string has any digits otherwise just split the string

        word2RemoveList = ['|', 'TYPICAL', 'FLOOR', 'PLAN']

        # print("The original string is : " + nameOfFloor)

        if "|" in nameOfFloor:

            nameOfFloor = nameOfFloor[nameOfFloor.find("|"):].upper()

        # clean
        for word2Remove in word2RemoveList:

            nameOfFloor = nameOfFloor.replace(word2Remove, "")

        # translate
        if ("&" in nameOfFloor):

            nameOfFloor = nameOfFloor.replace("&", ',')

        typeOfString = self.checkString4AlphaDigits(nameOfFloor)  # ALPHA, DIGITS, ALPHANUM

        # print("determined type of string as : " + typeOfString)

        if ("DIGITS" in typeOfString):  # nameOfFloor is not None and hasDigits):

            # Convert String ranges to list
            # Using sum() + list comprehension + enumerate() + split()

            # print("The original string is : " + nameOfFloor)
            # remove spaces and alphabhets
            nameOfFloor = re.sub(r'[a-z]|[A-Z]|\s|\t|\|', '', nameOfFloor)

            # print("After removing spaces/alphabhets string is now : " + nameOfFloor)

            # extract the number ranges

            # nameOfFloor = re.sub("[^0123456789\,\-]", "", nameOfFloor)
            nameOfFloor = re.sub(r"[^0-9,\-]", "", nameOfFloor)

            if (nameOfFloor[0] == "-"):
                nameOfFloor = nameOfFloor[1:]
            # print("The number range from string is : " + nameOfFloor)

            # printing original string
            # print("The string is :" + nameOfFloor)
            if (nameOfFloor[0] == ","):
                nameOfFloor = nameOfFloor[1:]
            # print("The final string is :" + nameOfFloor)
            # Convert String ranges to list
            # Using sum() + list comprehension + enumerate() + split()
            res = sum(
                ((list(range(*[int(b) + c for c, b in enumerate(a.split('-'))])) if ('-' in a or ' ' in a) else [a]) for
                 a in re.split(',|\s', nameOfFloor)), [])
            # if '-' in a else [int(a)]) for a in nameOfFloor.split(',')), [])

            # printing result
            # print("List after conversion from string : " + str(res))

            # convert them to ordinal words 1 First 2 secound 4 fourth etc ...
            wordResults = []
            for numberOfFlr in res:
                wordResults.append(num2words(numberOfFlr, to='ordinal').upper())

            retVal = wordResults

        elif ("ALPHANUM" in typeOfString):
            nameOfFloor = re.sub(r'|\s|\t|\|', '', nameOfFloor)
            # print ("after cleanup:" + nameOfFloor.strip())

            if (nameOfFloor[0] == "-"):
                nameOfFloor = nameOfFloor[1:]
            # print("The mixed word and number range is : " + nameOfFloor)

            wordResults = []

            for tok in nameOfFloor.split(","):
                if (tok.isnumeric()):
                    asword = num2words(tok, to='ordinal').upper()
                    wordResults.append(asword)
                else:
                    wordResults.append(tok)
            retVal = wordResults


        elif ("ONLYTEXT" in typeOfString):  # (not hasDigits and (","  in nameOfFloor or "-"  in nameOfFloor) ) :
            """ some have a words itself """
            words2Remove = ['FLOOR', 'PLAN', 'TYPICAL']

            # print("The original string is : " + nameOfFloor)
            for toRemove in words2Remove:
                nameOfFloor = nameOfFloor.replace(toRemove, "")

            # remove spaces
            nameOfFloor = re.sub(r'|\s|\t|\|', '', nameOfFloor)
            if ("&" in nameOfFloor):
                nameOfFloor = nameOfFloor.replace("&", ',')
            # print("After removing spaces string is now : " + nameOfFloor)

            if (nameOfFloor[0] == "-"):
                nameOfFloor = nameOfFloor[1:]
            # print("The word-number range is : " + nameOfFloor)

            # printing original string
            # print("The string is :" + nameOfFloor)
            if (nameOfFloor[0] == ","):
                nameOfFloor = nameOfFloor[1:]
                # print("The final string is :" + nameOfFloor)

            wordResults = []
            for nameStr in nameOfFloor.split(","):
                wordResults.append(nameStr)

            retVal = wordResults

        return retVal

    def Check_Firedoor(self):
        results = []

        if "typical" in self.f_name.lower():
            typical_fname = self.determineFloorNumbers(self.f_name)
            for floor_Name in typical_fname:
                for firedoor_id, firedoor_values in self._spatial.records(self.Fd_Dict, self.f_poly):
                    firedoor_name = firedoor_values[0].replace("\n"," ")
                    fd_name = firedoor_name.lower().replace(" ","")
                    fd_polygon = firedoor_values[1]
                    # fd_Text_point = firedoor_values[2]


                    if self.f_poly.contains(fd_polygon) or self.f_poly.touches(fd_polygon)  or round(self.f_poly.distance(fd_polygon),2)==0.0:

                        result = {
                            "BUILDING_ID": self.b_id,
                            "BUILDING_LABEL": self.b_name,
                            "FLOOR_ID": self.f_id,
                            "FLOOR_LABEL": floor_Name,
                            "CONTAINER_ID": "None",
                            "CONTAINER_LABEL": "None",
                            "CONATAINER_INOUT": "Inside" if "inside" in fd_name else "Outside",
                            "FIREDOOR_INOUT": "Inside" if "inside" in fd_name else "Outside",
                            "FIREDOOR_ID": firedoor_id,
                            "FIREDOOR_LABEL": firedoor_name,
                            "FIREDOOR_TOUCH_TO_STAIRCASE": "No",
                        }
                        results.append(result)

        else:


            for firedoor_id, firedoor_values in self._spatial.records(self.Fd_Dict, self.f_poly):
                firedoor_name = firedoor_values[0].replace("\n"," ")
                fd_name = firedoor_name.lower().replace(" ","")
                fd_polygon = firedoor_values[1]

                if self.f_poly.contains(fd_polygon) or self.f_poly.touches(fd_polygon)  or round(self.f_poly.distance(fd_polygon),2)==0.0:

                    result = {
                        "BUILDING_ID": self.b_id,
                        "BUILDING_LABEL": self.b_name,
                        "FLOOR_ID": self.f_id,
                        "FLOOR_LABEL": self.f_name,
                        "CONTAINER_ID": "None",
                        "CONTAINER_LABEL": "None",
                        "CONATAINER_INOUT": "Inside" if "inside" in fd_name else "Outside",
                        "FIREDOOR_INOUT": "Inside" if "inside" in fd_name else "Outside",
                        "FIREDOOR_ID": firedoor_id,
                        "FIREDOOR_LABEL": firedoor_name,
                        "FIREDOOR_TOUCH_TO_STAIRCASE": "No",
                    }
                    results.append(result)

        return results

class _PumpRoomIndex:
    """Lazy spatial lookups shared only by pump-room checks in one report."""

    def __init__(self):
        self._layers = {}
        self._passage_found = False
        self._passage = None

    def candidates(self, layer, records, shape, *, keywords=(), padding=0.0):
        # The tree only rejects distant envelopes. Keep the existing exact predicates
        # and restore dictionary order because one shape can have several labels.
        if not records or shape.is_empty:
            return
        if layer not in self._layers:
            from shapely.strtree import STRtree
            entries = []
            for key, value in records.items():
                if keywords:
                    label = value[0].lower().replace(" ", "")
                    if not any(word in label for word in keywords):
                        continue
                entries.append((key, value))
            self._layers[layer] = entries, STRtree([value[1] for _, value in entries])

        entries, tree = self._layers[layer]
        if not entries:
            return
        if padding:
            left, bottom, right, top = shape.bounds
            shape = box(left - padding, bottom - padding, right + padding, top + padding)
        for position in sorted(tree.query(shape)):
            yield entries[position]

    def first_passage(self, walls, passages):
        # This is deliberately drawing-wide, in wall order followed by passage order.
        if not self._passage_found:
            for wall in walls.values():
                for _, passage in self.candidates("passages", passages, wall[1]):
                    if wall[1].contains(passage[1]):
                        self._passage = passage[1]
                        self._passage_found = True
                        return self._passage
            self._passage_found = True
        return self._passage


class FloorContainAccessoryUseAndSump:

    def __init__(self, b_id, b_name, f_id, f_name, f_poly, AccessoryUseDict, StairCaseDict_Pump, FFIDict,FirewallDict,FireTowerDict,StaircaseDict,FireDoorDict,passage_data, pump_room_index=None):
        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.AccessoryUseDict = AccessoryUseDict
        self.StairCaseDict_Pump = StairCaseDict_Pump
        self.FFIDict = FFIDict
        self.FWDict = FirewallDict
        self.FTDict = FireTowerDict
        self.FT_ST_Dict = StaircaseDict
        self.FD_Dict = FireDoorDict
        self.Pass_Dict = passage_data
        self._index = pump_room_index if pump_room_index is not None else _PumpRoomIndex()
        self._walls = None

    def _candidate_walls(self):
        # A wall may extend outside the floor and still contain a room or stair.
        if self._walls is None:
            self._walls = list(self._index.candidates("walls", self.FWDict, self.f_poly))
        return self._walls

    def FloorcontainsAccessouryAndFFi(self, *, skip_unused_sumps=False):
        rooms = [
            (key, value) for key, value in self._index.candidates(
                "pump_rooms", self.AccessoryUseDict, self.f_poly,
                keywords=("pumphouse", "moterroom"))
            if self.f_poly.contains(value[1])
        ]
        # Keep every matching (wall, room) pair, even if a room occurs repeatedly.
        accessories = []
        if rooms:
            for _, wall in self._candidate_walls():
                for key, room in rooms:
                    if wall[1].contains(room[1]):
                        accessories.append([key, room[0], room[1], room[2]])

        if skip_unused_sumps and not accessories:
            return [], []

        keywords = ("firesump", "firesumptank", "firetanksump", "firewatertanksump", "firewatersump")
        sumps = [
            [key, sump[0], sump[1], sump[2]]
            for key, sump in self._index.candidates("sumps", self.FFIDict, self.f_poly, keywords=keywords)
            if self.f_poly.contains(sump[1])
        ]
        return accessories, sumps

    def PassageInsideFireWall(self):
        return self._index.first_passage(self.FWDict, self.Pass_Dict)

    def _check_connectivity(self, container_polygon, acess_polygon, max_dist=0.10):
        def touches_or_near(poly1, poly2, dist=max_dist):
            return poly1.touches(poly2) or round(poly1.distance(poly2), 2) <= dist

        pass_polygon = self.PassageInsideFireWall()
        # Leave room for rounding to two decimals, then apply the exact test.
        padding = max(0.0, max_dist) + 0.01
        for fd_id, fd_poly in self._index.candidates(
                "doors", self.FD_Dict, container_polygon, padding=padding):
            fd_polygon = fd_poly[1]
            if not touches_or_near(fd_polygon, container_polygon):
                continue
            if touches_or_near(fd_polygon, acess_polygon):
                return "Yes"

            if pass_polygon and touches_or_near(fd_polygon, pass_polygon):
                for fd2_id, fd2_poly in self._index.candidates(
                        "doors", self.FD_Dict, acess_polygon, padding=padding):
                    if fd2_id == fd_id:
                        continue
                    fd2_polygon = fd2_poly[1]
                    if touches_or_near(fd2_polygon, pass_polygon) and touches_or_near(fd2_polygon, acess_polygon):
                        return "Yes"
        return "No"

    def _staircase_matches(self):
        # Stair containment is independent of the pump room. Keep wall-first order.
        stairs = [
            (key, stair) for key, stair in self._index.candidates(
                "pump_stairs", self.StairCaseDict_Pump, self.f_poly)
            if self.f_poly.contains(stair[1])
        ]
        matches = []
        if stairs:
            for wall_id, wall in self._candidate_walls():
                for stair_id, stair in stairs:
                    if wall[1].contains(stair[1]):
                        matches.append((wall_id, wall[1], stair_id, stair[0]))
        if matches:
            return matches

        # Only fall back when no wall/stair combination produced a row, even if
        # every connectivity result for those rows would be "No".
        for tower_id, tower in self._index.candidates("towers", self.FTDict, self.f_poly):
            if not self.f_poly.contains(tower[1]):
                continue
            for stair_id, stair in self._index.candidates("tower_stairs", self.FT_ST_Dict, tower[1]):
                if tower[1].contains(stair[1]):
                    matches.append((tower_id, tower[1], stair_id, stair[0]))
        return matches

    def get_Staircase_Containment_then_Check_SumpPump(self):
        accessories, sumps = self.FloorcontainsAccessouryAndFFi(skip_unused_sumps=True)
        if not accessories:
            return []

        matches = self._staircase_matches()
        if not matches:
            return []

        # The original sump flag is shared by all rows on this floor.
        connected_pump = any(
            round(accessory[2].distance(sump[2]), 2) <= 0.4
            for accessory in accessories for sump in sumps
        )
        connectivity = {}
        final_output = []
        for accessory_id, accessory_name, accessory_polygon, _ in accessories:
            for container_id, container_polygon, staircase_id, staircase_label in matches:
                # Multiple staircases in one container share the same door check.
                pair = (container_id, accessory_id)
                if pair not in connectivity:
                    connectivity[pair] = self._check_connectivity(container_polygon, accessory_polygon)
                final_output.append({
                    "BLDG_ID": self.b_id,
                    "BLDG_LABEL": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_LABEL": self.f_name,
                    "CONTAINER_ID": accessory_id,
                    "CONTAINER_NAME": accessory_name,
                    "STAIRCASE_ID": staircase_id,
                    "STAIRCASE_LABEL": staircase_label,
                    "STAIRCASE_INSIDE": connectivity[pair],
                    "SUMP_CONNECTED_WITH_PUMP": "Yes" if connected_pump else "No"
                })

        found_yes = any(stair_inside["STAIRCASE_INSIDE"] == "Yes" for stair_inside in final_output)
        if found_yes:
            final_output = [stair_inside for stair_inside in final_output if stair_inside["STAIRCASE_INSIDE"] == "Yes"]
        return final_output

class LiftStairINFireWall:
    def __init__(self,b_id,b_name,f_id,f_name,f_poly,fwall_dict,lift_dict,stair_dict,lobby_dict,fdopening_data,FireDoorDict, spatial_index=None):
        self.b_id=b_id
        self.b_name=b_name
        self.f_id=f_id
        self.f_name=f_name
        self.f_poly=f_poly
        self.fwall_dict=fwall_dict
        self.lift_dict=lift_dict
        self.stair_dict=stair_dict
        self.lobby_dict=lobby_dict
        self.fdopening_data = fdopening_data
        self.FireDoorDict = FireDoorDict
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()

    def getContainedFacilities(self,facility:dict):
        lst =[]
        for fw_id, fw_value in self._spatial.records(facility, self.f_poly):

            if self.f_poly.contains(fw_value[1]):

                lst.append((fw_id, fw_value))
        return lst

    def getContainedFWall(self,poly,lst_fwall:list):

        for fw_id,fw_data in lst_fwall:

            if fw_data[1].contains(poly):

                return fw_id,fw_data[0]

        return None

    def getContainedFWall_OpenDoor(self,fd_Open_id,FdOpne_data,lst_fwall:list):

        for fw_id,fw_data in lst_fwall:

            if fw_data[1].contains(FdOpne_data[2]):

                return fw_id,fw_data[0],fd_Open_id,FdOpne_data[0],"Inside",FdOpne_data[3]
            else:
                return fw_id, fw_data[0], fd_Open_id, FdOpne_data[0], "Outside",FdOpne_data[3]
        return None

    def get_lift_stair(self):

        lst_data = []
        lst_fwall = self.getContainedFacilities(self.fwall_dict)
        lst_lift = self.getContainedFacilities(self.lift_dict)
        lst_stair = self.getContainedFacilities(self.stair_dict)
        lst_lobby = self.getContainedFacilities(self.lobby_dict)


        for lft_id,lft_data in lst_lift:
            Lift_Name = lft_data[0].replace("\n"," ")

            lift_dct = {
                "BLDG_ID": self.b_id,
                "BLDG_LABEL": self.b_name,
                "FLOOR_ID": self.f_id,
                "FLOOR_LABEL": self.f_name,
                "LIFT_STAIR_IN_FIRE_WALL": Lift_Name,
                "FIRE_WALL_ID":"None",
                "FIRE_WALL_LABEL": "None",
                "STATUS": "No"
            }

            if lst_fwall:

                lft_fwall= self.getContainedFWall(lft_data[1],lst_fwall)

                if lft_fwall:
                    lift_dct["FIRE_WALL_ID"] = lft_fwall[0]
                    lift_dct["FIRE_WALL_LABEL"] = lft_fwall[1]
                    lift_dct["STATUS"] = "Yes"

            lst_data.append(lift_dct)

        for stair_id, stair_data in lst_stair:

            stair_dct = {
                "BLDG_ID": self.b_id,
                "BLDG_LABEL": self.b_name,
                "FLOOR_ID": self.f_id,
                "FLOOR_LABEL": self.f_name,
                "LIFT_STAIR_IN_FIRE_WALL": stair_data[0],
                "FIRE_WALL_ID": "None",
                "FIRE_WALL_LABEL": "None",
                "STATUS": "No"
            }

            if lst_fwall:

                stair_fwall = self.getContainedFWall(stair_data[1],lst_fwall)

                if stair_fwall:
                    stair_dct["FIRE_WALL_ID"] = stair_fwall[0]
                    stair_dct["FIRE_WALL_LABEL"] = stair_fwall[1]
                    stair_dct["STATUS"] = "Yes"

            lst_data.append(stair_dct)

        for lobby_id, lobby_data in lst_lobby:

            lobby_dct = {
                "BLDG_ID": self.b_id,
                "BLDG_LABEL": self.b_name,
                "FLOOR_ID": self.f_id,
                "FLOOR_LABEL": self.f_name,
                "LIFT_STAIR_IN_FIRE_WALL": lobby_data[0],
                "FIRE_WALL_ID": "None",
                "FIRE_WALL_LABEL": "None",
                "STATUS": "No"
            }
            if lst_fwall:

                lobby_fwall = self.getContainedFWall(lobby_data[1], lst_fwall)

                if lobby_fwall:
                    lobby_dct["FIRE_WALL_ID"] = lobby_fwall[0]
                    lobby_dct["FIRE_WALL_LABEL"] = lobby_fwall[1]
                    lobby_dct["STATUS"] = "Yes"

            lst_data.append(lobby_dct)



        return lst_data

    def get_FDoor_FDOpening(self):
        FD_data=[]

        lst_fwall = self.getContainedFacilities(self.fwall_dict)

        fireD_Open = self.getContainedFacilities(self.fdopening_data)


        for fd_Open_id,FdOpne_data in fireD_Open:
            lift_dct = {
                "BLDG_ID": self.b_id,
                "BLDG_LABEL": self.b_name,
                "FLOOR_ID": self.f_id,
                "FLOOR_LABEL": self.f_name,
                "FIRE_WALL_ID":"None",
                "FIRE_WALL_LABEL": "None",
                "FIRE_DOOR_ID": "None",
                "FIRE_DOOR_LABEL": "None",
                "FIRE_DOOR_OPENING_LABEL": "None",
                "FIRE_DOOR_OPENING": "None",


            }

            if lst_fwall:

                Fdoor_fwall= self.getContainedFWall_OpenDoor(fd_Open_id,FdOpne_data,lst_fwall)

                if Fdoor_fwall:
                    lift_dct["FIRE_WALL_ID"] = Fdoor_fwall[0]
                    lift_dct["FIRE_WALL_LABEL"] = Fdoor_fwall[1]
                    lift_dct["FIRE_DOOR_ID"] = Fdoor_fwall[2]
                    lift_dct["FIRE_DOOR_LABEL"] = Fdoor_fwall[5]
                    lift_dct["FIRE_DOOR_OPENING_LABEL"] = Fdoor_fwall[3]
                    lift_dct["FIRE_DOOR_OPENING"] = Fdoor_fwall[4]



            FD_data.append(lift_dct)

        return FD_data

    def get_Staircase_Lift(self):
        list_data = []

        def lift_edges():
            for lift_id, lift in self._spatial.records(self.lift_dict, self.f_poly):
                if not self.f_poly.contains(lift[1]) or lift[2].dxftype() != "LWPOLYLINE":
                    continue
                name = lift[0].replace("\n", " ")
                for entity in lift[2].virtual_entities():
                    if entity.dxftype() == "LINE":
                        start, end = entity.dxf.start, entity.dxf.end
                        yield lift_id, name, LineString([(start.x, start.y), (end.x, end.y)])

        # Build once on the first staircase and reuse for the remaining stairs.
        edge_index = _FFIDataIndex()
        for stc_id, stc_poly in self._spatial.records(self.stair_dict, self.f_poly):
            stair_polygon = stc_poly[1]
            stair_name = stc_poly[0].replace("\n"," ")
            if self.f_poly.contains(stair_polygon):
                touches = {}
                for (lift_id, name, line), _ in edge_index.near(
                        "lift_edges", stair_polygon, lift_edges, lambda edge: edge[2], padding=0.01):
                    if stair_polygon.touches(line) or round(stair_polygon.distance(line), 2) == 0.0:
                        key = (lift_id, name)
                        touches[key] = touches.get(key, 0) + 1

                for (lf_id, lift_name), touch_count in touches.items():
                    if touch_count > 3:
                        lift_dct = {
                            "BLDG_ID": self.b_id,
                            "BLDG_LABEL": self.b_name,
                            "FLOOR_ID": self.f_id,
                            "FLOOR_LABEL": self.f_name,
                            "STAIRCASE_ID": stc_id,
                            "STAIRCASE_LABEL": stair_name,
                            "LIFT_ID": lf_id,
                            "LIFT_LABEL": lift_name,
                            "LIFT_TOUCHES_TO_STAIRCASE": "Yes",
                        }

                        list_data.append(lift_dct)

        return list_data

class check_lift_stair_data:

    def __init__(self, b_id,b_name,f_id,f_name,f_poly,stai_Dict,lift_dict,commb_dict,park_dict,resib_dict,indb_dict,speub_dict,balc_dict, spatial_index=None):
        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.stai_Dict = stai_Dict
        self.lift_dict = lift_dict
        self.commb_dict = commb_dict
        self.park_dict = park_dict
        self.resib_dict = resib_dict
        self.indb_dict = indb_dict
        self.speub_dict = speub_dict
        self.balc_dict = balc_dict
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()

    def check_lift_stair(self):
        final_result=[]
        stair_count=0
        lift_count=0
        total_parking_area = 0.0
        total_resibua_area = 0.0
        total_commbua_area = 0.0
        total_indbua_area = 0.0
        total_specbua_area = 0.0
        total_balcony_area = 0.0
        for staircase_id, staircase_valuse in self._spatial.records(self.stai_Dict, self.f_poly):
            if self.f_poly.contains(staircase_valuse[1]):

                stair_count += 1

        for lift_id, lift_valuse in self._spatial.records(self.lift_dict, self.f_poly):
            if self.f_poly.contains(lift_valuse[1]):
                # print(self.f_name,lift_valuse[0])
                lift_count += 1

        for park_id, park_valuse in self._spatial.records(self.park_dict, self.f_poly, column=0):

            park_poly =park_valuse[0] #park_valuse[1]
            if self.f_poly.contains(park_poly):
                total_parking_area += park_poly.area

            # Residential BUA
        for resi_id, resi_valuse in self._spatial.records(self.resib_dict, self.f_poly):
            res_poly = resi_valuse[1]
            if self.f_poly.contains(res_poly):
                total_resibua_area += res_poly.area

            # Commercial BUA
        for comm_id, comm_valuse in self._spatial.records(self.commb_dict, self.f_poly):
            comm_poly = comm_valuse[1]
            if self.f_poly.contains(comm_poly):
                total_commbua_area += comm_poly.area

            # Industrial BUA
        for indu_id, indu_valuse in self._spatial.records(self.indb_dict, self.f_poly):
            ind_poly = indu_valuse[1]
            if self.f_poly.contains(ind_poly):
                total_indbua_area += ind_poly.area

            # Special BUA
        for spec_id, spec_valuse in self._spatial.records(self.speub_dict, self.f_poly):
            sp_poly = spec_valuse[1]
            if self.f_poly.contains(sp_poly):
                total_specbua_area += sp_poly.area

        for balcony_id, balcony_valuse in self._spatial.records(self.balc_dict, self.f_poly):
            balc_poly=balcony_valuse[1]
            if self.f_poly.contains(balc_poly):
                total_balcony_area += balc_poly.area

            # Total BUA area
        total_bua_area = (
                total_resibua_area
                + total_commbua_area
                + total_indbua_area
                + total_specbua_area
                +total_parking_area
                +total_balcony_area
        )

        result = {
            "BLDG_NAME": str(self.b_name),
            "FLOOR_NAME": str(self.f_name),
            "FLOOR_TYPE": "_Floor",
            "NO_OF_STAIRS": str(stair_count),
            "NO_OF_LIFTS": str(lift_count),
            "FLOOR_AREA": str(round(total_bua_area, 2)),
            "BLDG_HEIGHT": "0",
            "NO_OF_STAIRS_REQUIRED": "0",
            "STATUS": "OK",
            "APPLICABLE_RULE": ""
        }

        final_result.append(result)
        return final_result

class staircase_overlapping:

    def __init__(self, b_id, b_name, f_id, f_name, f_poly, StairCaseDict, StairCaseBlockData, FireDoorBlockDict):

        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.StairCaseDict = StairCaseDict
        self.StairCaseBlockData = StairCaseBlockData
        self.FireDoorBlockDict = FireDoorBlockDict

    # def checking_stairCase_OverLapping(self, stair_id, stair_name, stair_polygon, firedoor_polygon):
    #
    #     Over_Lapping = []  # List to store overlap details
    #
    #     # Loop through each staircase block to check for overlapping
    #     for block_id_stair, stair_values in self.StairCaseBlockData.items():
    #
    #         #  values:-  polygon, intersection points, and arc distance
    #         stair_Block_poly = stair_values[1]
    #         stair_intersection_points = stair_values[2]
    #         stair_max_arc_dist = stair_values[3]
    #
    #         # First, check if the staircase polygon contains or intersects the stairacse landing zone block polygon
    #         if stair_polygon.contains(stair_Block_poly) or stair_polygon.intersects(stair_Block_poly):
    #
    #             # Now check if the staircase polygon  also intersects with a fire door polygon
    #             if stair_polygon.intersects(firedoor_polygon):
    #
    #                 Overlapping_Distnace = 0.0  # Default overlapping distance
    #
    #                 # Check if staircase block polygon and fire door polygon intersect
    #                 if stair_Block_poly.intersects(firedoor_polygon):
    #
    #                     #  minimum overlap distance
    #                     overlapping_min_dist = float('inf')
    #
    #                     #  distance between staircase line intersection points and fire door polygon
    #                     overlapping_dist = round(stair_intersection_points.distance(firedoor_polygon), 2)
    #
    #                     # Keep the smallest  overlap distance
    #                     if overlapping_dist < overlapping_min_dist:
    #                         overlapping_min_dist = overlapping_dist
    #
    #                     Overlapping_Distnace = overlapping_min_dist
    #
    #                 Final_dict = {
    #                     "BUILDING_ID": self.b_id,
    #                     "BUILDING_LABEL": self.b_name,
    #                     "FLOOR_ID": self.f_id,
    #                     "FLOOR_LABEL": self.f_name,
    #                     "STAIRCASE_ID": stair_id,
    #                     "STAIRCASE_LABEL": stair_name,
    #                     "ARC_DISTANCE": str(stair_max_arc_dist) if stair_max_arc_dist else "0.0",
    #                     "OVERLAPPING_DISTANCE": str(Overlapping_Distnace) if Overlapping_Distnace else "0.0",
    #                 }
    #
    #                 Over_Lapping.append(Final_dict)
    #
    #     return Over_Lapping

    def _matching_landings(self, stair_polygon, index):
        candidates = index.near(
            "landings", stair_polygon, self.StairCaseBlockData.values, lambda row: row[1]
        )
        for stair_values, _ in candidates:
            stair_Block_poly = stair_values[1]
            if stair_polygon.contains(stair_Block_poly) or stair_polygon.intersects(stair_Block_poly):
                yield stair_values

    def checking_stairCase_OverLapping(self, stair_id, stair_name, stair_polygon, firedoor_polygon,
                                      landings=None):

        Over_Lapping = []

        nearest_landing = None
        min_distance = float('inf')

        if landings is None:
            landings = self._matching_landings(stair_polygon, _FFIDataIndex())

        # The first landing in drawing order wins when distances are equal.
        for stair_values in landings:
            stair_Block_poly = stair_values[1]
            landing_distance = stair_Block_poly.distance(firedoor_polygon)

            if landing_distance < min_distance:
                min_distance = landing_distance
                nearest_landing = stair_values

        # Process nearest landing zone only
        if nearest_landing is not None:

            stair_Block_poly = nearest_landing[1]
            stair_intersection_points = nearest_landing[2]
            stair_max_arc_dist = nearest_landing[3]

            if stair_polygon.intersects(firedoor_polygon):

                Overlapping_Distnace = 0.0

                # YOUR ORIGINAL OVERLAPPING DISTANCE LOGIC
                if stair_Block_poly.intersects(firedoor_polygon):

                    overlapping_min_dist = float('inf')

                    overlapping_dist = round(stair_intersection_points.distance(firedoor_polygon), 2)

                    if overlapping_dist < overlapping_min_dist:
                        overlapping_min_dist = overlapping_dist

                    Overlapping_Distnace = overlapping_min_dist

                Final_dict = {
                    "BUILDING_ID": self.b_id,
                    "BUILDING_LABEL": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_LABEL": self.f_name,
                    "STAIRCASE_ID": stair_id,
                    "STAIRCASE_LABEL": stair_name,
                    "ARC_DISTANCE": str(stair_max_arc_dist) if stair_max_arc_dist else "0.0",
                    "OVERLAPPING_DISTANCE": str(Overlapping_Distnace) if Overlapping_Distnace else "0.0",
                }

                Over_Lapping.append(Final_dict)

        return Over_Lapping

    def get_Stairase_And_Fire_Door(self, overlap_index=None):
        if overlap_index is None:
            overlap_index = _FFIDataIndex()

        final_result = []
        stairs = overlap_index.near(
            "stairs", self.f_poly, self.StairCaseDict.items, lambda item: item[1][1]
        )
        for (stair_id, staircase_poly), _ in stairs:
            stair_polygon = staircase_poly[1]
            if not self.f_poly.contains(stair_polygon):
                continue

            # Only doors intersecting this staircase can produce an overlap row.
            doors = overlap_index.near(
                "fire_doors", stair_polygon, self.FireDoorBlockDict.values, lambda row: row[1]
            )
            landings = None
            for fired_values, _ in doors:
                if not self.f_poly.contains(fired_values[1]):
                    continue

                # Reuse the eligible landings, but select the nearest for each door.
                if landings is None:
                    landings = list(self._matching_landings(stair_polygon, overlap_index))
                final_result.extend(self.checking_stairCase_OverLapping(
                    stair_id, staircase_poly[0], stair_polygon, fired_values[1], landings
                ))

        if final_result:
            return final_result

class check_stairacse_data:

    def __init__(self, b_id,b_name,f_id,f_name,f_poly,stai_Dict,sect_Dict, spatial_index=None):
        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.stai_Dict = stai_Dict
        self.sect_Dict = sect_Dict
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()
        # self.stair_exc = stair_exc

    def checkString4AlphaDigits(self, nameOfFloor: str):

        nameOfFloor = nameOfFloor.upper()

        word2RemoveList = ['|', 'TYPICAL', 'FLOOR', 'PLAN']

        pIndex = nameOfFloor.find("|")

        if pIndex > -1:
            nameOfFloor = nameOfFloor[pIndex:].upper()

        for word2Remove in word2RemoveList:
            nameOfFloor = nameOfFloor.replace(word2Remove, "")

        # nameOfFloor_Check = re.sub(r'|\s|\t|\,|\-|\*|', '', nameOfFloor)

        nameOfFloor_Check = re.sub(r'[\s\t,\-*]', '', nameOfFloor)

        isAlpha = nameOfFloor_Check.isalpha()  # check if string is only alpha a-z

        isAlphaNum = nameOfFloor_Check.isalnum()  # check if string has digits and alpha

        isDigits = nameOfFloor_Check.isnumeric()  # only digits

        # print("check str",nameOfFloor_Check )
        # print ("  Alpha, isAlphaNum, has Digits ", isAlpha, isAlphaNum, isDigits)

        if (isDigits and isAlphaNum and not (isAlpha)):

            return "DIGITS"

        elif ((isAlpha and isAlphaNum) and not (isDigits)):

            return "ONLYTEXT"

        elif (isAlphaNum and not (isDigits and isAlpha)):

            return "ALPHANUM"
        else:

            logging.warning("unknown, default to ALPHA ")

            return "ONLYTEXT"

    def determineFloorNumbers(self, nameOfFloor: str):

        retVal = []

        # check if string has any digits otherwise just split the string

        word2RemoveList = ['|', 'TYPICAL', 'FLOOR', 'PLAN']

        # print("The original string is : " + nameOfFloor)

        if "|" in nameOfFloor:
            nameOfFloor = nameOfFloor[nameOfFloor.find("|"):].upper()

        # clean
        for word2Remove in word2RemoveList:
            nameOfFloor = nameOfFloor.replace(word2Remove, "")

        # translate
        if ("&" in nameOfFloor):
            nameOfFloor = nameOfFloor.replace("&", ',')

        typeOfString = self.checkString4AlphaDigits(nameOfFloor)  # ALPHA, DIGITS, ALPHANUM

        # print("determined type of string as : " + typeOfString)

        if ("DIGITS" in typeOfString):  # nameOfFloor is not None and hasDigits):

            # Convert String ranges to list
            # Using sum() + list comprehension + enumerate() + split()

            # print("The original string is : " + nameOfFloor)
            # remove spaces and alphabhets
            nameOfFloor = re.sub(r'[a-z]|[A-Z]|\s|\t|\|', '', nameOfFloor)

            # print("After removing spaces/alphabhets string is now : " + nameOfFloor)

            # extract the number ranges

            # nameOfFloor = re.sub("[^0123456789\,\-]", "", nameOfFloor)
            nameOfFloor = re.sub(r"[^0-9,\-]", "", nameOfFloor)

            if (nameOfFloor[0] == "-"):
                nameOfFloor = nameOfFloor[1:]
            # print("The number range from string is : " + nameOfFloor)

            # printing original string
            # print("The string is :" + nameOfFloor)
            if (nameOfFloor[0] == ","):
                nameOfFloor = nameOfFloor[1:]
            # print("The final string is :" + nameOfFloor)
            # Convert String ranges to list
            # Using sum() + list comprehension + enumerate() + split()
            res = sum(
                ((list(range(*[int(b) + c for c, b in enumerate(a.split('-'))])) if ('-' in a or ' ' in a) else [a]) for
                 a in re.split(',|\s', nameOfFloor)), [])
            # if '-' in a else [int(a)]) for a in nameOfFloor.split(',')), [])

            # printing result
            # print("List after conversion from string : " + str(res))

            # convert them to ordinal words 1 First 2 secound 4 fourth etc ...
            wordResults = []
            for numberOfFlr in res:
                wordResults.append(num2words(numberOfFlr, to='ordinal').upper())

            retVal = wordResults

        elif ("ALPHANUM" in typeOfString):
            nameOfFloor = re.sub(r'|\s|\t|\|', '', nameOfFloor)
            # print ("after cleanup:" + nameOfFloor.strip())

            if (nameOfFloor[0] == "-"):
                nameOfFloor = nameOfFloor[1:]
            # print("The mixed word and number range is : " + nameOfFloor)

            wordResults = []

            for tok in nameOfFloor.split(","):
                if (tok.isnumeric()):
                    asword = num2words(tok, to='ordinal').upper()
                    wordResults.append(asword)
                else:
                    wordResults.append(tok)
            retVal = wordResults


        elif ("ONLYTEXT" in typeOfString):  # (not hasDigits and (","  in nameOfFloor or "-"  in nameOfFloor) ) :
            """ some have a words itself """
            words2Remove = ['FLOOR', 'PLAN', 'TYPICAL']

            # print("The original string is : " + nameOfFloor)
            for toRemove in words2Remove:
                nameOfFloor = nameOfFloor.replace(toRemove, "")

            # remove spaces
            nameOfFloor = re.sub(r'|\s|\t|\|', '', nameOfFloor)
            if ("&" in nameOfFloor):
                nameOfFloor = nameOfFloor.replace("&", ',')
            # print("After removing spaces string is now : " + nameOfFloor)

            if (nameOfFloor[0] == "-"):
                nameOfFloor = nameOfFloor[1:]
            # print("The word-number range is : " + nameOfFloor)

            # printing original string
            # print("The string is :" + nameOfFloor)
            if (nameOfFloor[0] == ","):
                nameOfFloor = nameOfFloor[1:]
                # print("The final string is :" + nameOfFloor)

            wordResults = []
            for nameStr in nameOfFloor.split(","):
                wordResults.append(nameStr)

            retVal = wordResults

        return retVal

    def ThreeFourFL_Stair(self,list_of_polygons,list_of_lines):

        max_riser=set()
        tot_riser=0

        for polygon in list_of_polygons:

            max_no_riser = 0

            for line in list_of_lines:

                line_pts_inside_poly=(round(polygon.distance(Point(pts)),1)==0.0 for pts in line.coords)

                if all(line_pts_inside_poly):

                    max_no_riser+=1

            tot_riser+=max_no_riser

            max_riser.add(max_no_riser)

        if max_riser:

            return max(max_riser),tot_riser

        return 0.0,tot_riser

    def min_line_dist(self,line_list):
        from shapely import distance
        lines = np.asarray(line_list, dtype=object)
        line_distance = set()
        for line in lines:
            mid_point = line.interpolate(line.length / 2)
            gaps = distance(line, lines).tolist()
            eligible = [i for i, gap in enumerate(gaps) if round(gap, 1) > 0.0]
            if eligible:
                widths = distance(mid_point, lines[eligible]).tolist()
                line_distance.update(round(width, 2) for width in widths)
        return min(line_distance) if line_distance else 0.0

    def find_min_length(self,*args):
        min_length = float('inf')

        for line in args[0]:
            length = round(line.length, 2)

            if length < min_length:
                min_length = length

        return round(min_length, 2) if min_length != float('inf') else 0.0

        # min_length= 0.0
        # #=*=
        # for line in args[0]:
        #
        #     length=round(line.length,2)
        #
        #     if length<min_length:
        #
        #         min_length=length
        #
        # return round(min_length,2)

    def Check_staircase(self):
        results = []
        for staircase_id, staircase_valuse in self._spatial.records(self.stai_Dict, self.f_poly):


            if self.f_poly.contains(staircase_valuse[1]):


                stair_label=staircase_valuse[0]

                line_list = staircase_valuse[3][0] + staircase_valuse[3][1]  # Merge first and second halves

                min_length=self.find_min_length(line_list)

                min_tread_width = self.min_line_dist(line_list)

                # print(self.f_name)
                if "typical" in self.f_name.lower():
                    typical_fname = self.determineFloorNumbers(self.f_name)

                    if typical_fname:
                        for typical_fname1 in typical_fname:
                            typical_1name = typical_fname1.lower()


                            for section_id, section_values in self.sect_Dict.items():

                                section_name = section_values[0].lower().replace("floor", "").replace(" ", "")

                                if typical_1name == section_name:


                                    minx, miny, maxx, maxy = section_values[1].bounds
                                    section_height = maxy - miny

                                    riser_height=0.0
                                    riser_count=0
                                    if any(sfl in stair_label.lower() for sfl in ("3fl","4fl","three","four","fourth")):

                                        riser_count,tot_riser=self.ThreeFourFL_Stair(staircase_valuse[4],staircase_valuse[5])

                                        if any(sfl in stair_label.lower() for sfl in ("3fl","three")):

                                            total_riser=tot_riser+riser_count
                                            if total_riser>0:
                                                riser_height = round(section_height/total_riser,2)

                                        else:

                                            total_riser1 = tot_riser
                                            if total_riser1>0:
                                                riser_height = round(section_height / total_riser1, 2)


                                    else:

                                        riser_count = len(staircase_valuse[3][0])

                                        riser_c = 2 * riser_count
                                        if riser_c>0:
                                            riser_height = round(section_height / riser_c, 2)

                                    number_of_steps = {
                                        "BLDG_ID": self.b_id,
                                        "BLUDG_LABEL": self.b_name,
                                        "FLOOR_ID": self.f_id,
                                        "FLOOR_LABEL": typical_fname1 + " Floor Plan",
                                        "STAIRCASE_ID": staircase_id,
                                        "STAIRCASE_LABEL": stair_label,
                                        "FLIGHT_WIDTH_METERS_REQUIRED": 0.0,
                                        "FLIGHT_WIDTH_METERS_PROPOSED": min_length,
                                        "TREAD_WIDTH_METERS_REQUIRED": 0.0,
                                        "TREAD_WIDTH_METERS_PROPOSED": round(min_tread_width, 2),
                                        "RISER_HEIGHT_METERS_PERMISSIBLE": 0.0,
                                        "RISER_HEIGHT_METERS_PROPOSED": riser_height,
                                        "RISER_NO_ONFLIGHT_PERMISSIBLE": 0.0,
                                        "RISER_NO_ONFLIGHT_PROPOSED": riser_count,

                                    }
                                    results.append(number_of_steps)


                else:
                    f_name_cleaned = self.f_name.lower().replace("floor plan", "").replace(" ", "")


                    for section_id, section_values in self.sect_Dict.items():

                        section_name = section_values[0].lower().replace(" ", "").replace("floor","")
                        # print(section_name)

                        if f_name_cleaned == section_name:
                            # print(f_name_cleaned,section_name)

                            minx, miny, maxx, maxy = section_values[1].bounds
                            section_height = maxy - miny

                            riser_height=0.0
                            riser_count=0
                            if any(sfl in stair_label.lower() for sfl in ("3fl", "4fl", "three", "four", "fourth")):

                                riser_count, tot_riser = self.ThreeFourFL_Stair(staircase_valuse[4],
                                                                                staircase_valuse[5])

                                if any(sfl in stair_label.lower() for sfl in ("3fl", "three")):

                                    total_riser = tot_riser + riser_count

                                    if total_riser>0:

                                        riser_height = round(section_height / total_riser, 2)

                                else:

                                    total_riser1 = tot_riser
                                    if total_riser1 > 0:

                                        riser_height = round(section_height / total_riser1, 2)

                            else:

                                riser_count = len(staircase_valuse[3][0])

                                riser_c = 2 * riser_count
                                if riser_c>0:

                                    riser_height = round(section_height / riser_c, 2)



                            number_of_steps = {
                                "BLDG_ID": self.b_id,
                                "BLUDG_LABEL": self.b_name,
                                "FLOOR_ID": self.f_id,
                                "FLOOR_LABEL": self.f_name,
                                "STAIRCASE_ID": staircase_id,
                                "STAIRCASE_LABEL": stair_label,
                                "FLIGHT_WIDTH_METERS_REQUIRED": 0.0,
                                "FLIGHT_WIDTH_METERS_PROPOSED": min_length,
                                "TREAD_WIDTH_METERS_REQUIRED": 0.0,
                                "TREAD_WIDTH_METERS_PROPOSED": round(min_tread_width, 2),
                                "RISER_HEIGHT_METERS_PERMISSIBLE": 0.0,
                                "RISER_HEIGHT_METERS_PROPOSED": riser_height,
                                "RISER_NO_ONFLIGHT_PERMISSIBLE": 0.0,
                                "RISER_NO_ONFLIGHT_PROPOSED": riser_count,

                            }
                            results.append(number_of_steps)

        return results

    # def Staircase_exception_data(self):
    #     results = []
    #     for staircase_id, staircase_valuse in self.stair_exc.items():
    #
    #
    #         if self.f_poly.contains(staircase_valuse[1]):
    #
    #             stair_label=staircase_valuse[0]
    #
    #             # print(self.f_name)
    #             if "typical" in self.f_name.lower():
    #                 typical_fname = self.determineFloorNumbers(self.f_name)
    #
    #                 if typical_fname:
    #                     for typical_fname1 in typical_fname:
    #                         typical_1name = typical_fname1.lower()
    #
    #
    #                         for section_id, section_values in self.sect_Dict.items():
    #
    #                             section_name = section_values[0].lower().replace("floor", "").replace(" ", "")
    #
    #                             if typical_1name == section_name:
    #
    #                                 number_of_steps = {
    #                                     "BLDG_ID": self.b_id,
    #                                     "BLUDG_LABEL": self.b_name,
    #                                     "FLOOR_ID": self.f_id,
    #                                     "FLOOR_LABEL": typical_fname1 + " FLOOR PLAN",
    #                                     "STAIRCASE_ID": staircase_id,
    #                                     "STAIRCASE_LABEL": stair_label,
    #                                 }
    #                                 results.append(number_of_steps)
    #
    #
    #             else:
    #
    #                 f_name_cleaned = self.f_name.lower().replace("floor plan", "").replace(" ", "")
    #
    #
    #                 for section_id, section_values in self.sect_Dict.items():
    #
    #                     section_name = section_values[0].lower().replace(" ", "").replace("floor","")
    #                     # print(section_name)
    #
    #                     if f_name_cleaned == section_name:
    #
    #                         number_of_steps = {
    #                             "BLDG_ID": self.b_id,
    #                             "BLUDG_LABEL": self.b_name,
    #                             "FLOOR_ID": self.f_id,
    #                             "FLOOR_LABEL": self.f_name,
    #                             "STAIRCASE_ID": staircase_id,
    #                             "STAIRCASE_LABEL": stair_label,
    #                         }
    #                         results.append(number_of_steps)
    #
    #     return results

class StaircaseBifurcated:

    def __init__(self,b_id,b_name,f_id,f_name,f_poly,st_bifurcated_data,FireDoorDict,stair_bifurcated_fd_data, spatial_index=None):
        self.b_id=b_id
        self.b_name=b_name
        self.f_id=f_id
        self.f_name=f_name
        self.f_poly=f_poly
        self.st_bifurcated_data=st_bifurcated_data
        self.FireDoor_Dict = FireDoorDict
        self.stair_bifurcated_fd_data = stair_bifurcated_fd_data
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()

    def PolygonContainPolygon(self, poly1, poly2):
        try:
            return (poly1.contains(poly2)or poly1.touches(poly2)or round(poly1.distance(poly2), 2) == 0.0)
        except Exception:

            logging.error(traceback.format_exc())
            return False
    def get_stair_bifurcated(self):

        stair_bifurcated_dict = []

        for stair_id, stair_values in self._spatial.records(self.st_bifurcated_data, self.f_poly, column=2):

            stair_polygon = stair_values[2]

            if self.f_poly.contains(stair_polygon):

                dc_res={
                    "BLDG_ID":self.b_id,
                    "BLDG_LABEL":self.b_name,
                    "FLOOR_ID":self.f_id,
                    "FLOOR_LABEL":self.f_name,
                    "STAIR_ID":stair_id,
                    "STAIR_LABEL":stair_values[0],
                }
                stair_bifurcated_dict.append(dc_res)

        return stair_bifurcated_dict

    def get_stair_bifurcated_firedoor(self):
        stair_bifurcated_dict = []

        for stair_id, stair_poly in self._spatial.records(self.stair_bifurcated_fd_data, self.f_poly) if self.stair_bifurcated_fd_data else ():

            try:

                if not self.PolygonContainPolygon( poly1=self.f_poly, poly2=stair_poly[1] ):
                    continue

                if "ground" not in self.f_name.lower().replace(" ", ""):
                    continue

                firedoor_found = False
                fd_id = "None"
                fd_name = "None"
                for fd_id1, fd_poly in self._spatial.records(self.FireDoor_Dict, stair_poly[1]) if self.FireDoor_Dict else ():
                    if self.PolygonContainPolygon( poly1=stair_poly[1], poly2=fd_poly[1] ):
                        firedoor_found = True
                        fd_id = fd_id1
                        fd_name = fd_poly[0]
                        break

                dc_res = {
                    "BLDG_ID": self.b_id,
                    "BLDG_LABEL": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_LABEL": self.f_name,
                    "STAIR_ID": stair_id,
                    "STAIR_LABEL": stair_poly[0],
                    "FIRE_DOOR_ID": fd_id,
                    "FIRE_DOOR_LABEL": fd_name,
                    "FIRE_DOOR_CONNECTED": "Yes" if firedoor_found else "No",
                }
                stair_bifurcated_dict.append(dc_res)
            except Exception:
                logging.error(traceback.format_exc())
        return stair_bifurcated_dict

class TD_and_DC:
    def __init__(self, b_id, b_name, f_id, f_name, f_poly, st_data, p_data, ft_data, fd_data,lobby_dict, spatial_index=None):
        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.st_data = st_data
        self.p_data = p_data
        self.ft_data = ft_data
        self.fd_data = fd_data
        self.lobby_data = lobby_dict
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()


    def _dc_sources(self, floor_stairs):
        """Return the measurement geometry and any associated staircase IDs."""
        tower_and_lobby_polygons = [values[1] for group in (self.ft_data, self.lobby_data)
                                   for _, values in self._spatial.records(group, self.f_poly) if self.f_poly.covers(values[1])]
        floor_regions = tower_and_lobby_polygons + [stair[1] for stair in floor_stairs.values()]

        sources = []
        for _, door in self._spatial.records(self.fd_data, self.f_poly, column=2):
            outline, label_point = door[1:3]
            if not self.f_poly.covers(label_point):
                continue
            # A strictly interior door is excluded even if it touches another region.
            if any(region.contains_properly(outline) for region in floor_regions):
                continue

            stair_ids = [sid for sid, stair in floor_stairs.items()
                         if shortest_line(stair[1].boundary, outline).length <= 0.1]
            if stair_ids or any(shortest_line(region.boundary, outline).length <= 0.1
                                for region in tower_and_lobby_polygons):
                sources.append((label_point, stair_ids))

        # Passages compare all qualifying doors. Only a floor with no such doors uses stairs directly.
        if sources:
            return sources
        return [(stair[1], (sid,)) for sid, stair in floor_stairs.items()]

    @staticmethod
    def _dc_distance(source, center_points):
        # Measuring the connecting segment avoids rounding a 4 m polygon gap below the cutoff.
        nearest_two = sorted(shortest_line(source, point).length for point in center_points)[:2]
        return next((distance for distance in nearest_two if distance >= 4.0), None)

    def get_dc(self):
        if "basement" in self.f_name.lower():
            return []
        floor_stairs = {sid: stair for sid, stair in self._spatial.records(self.st_data, self.f_poly) if self.f_poly.covers(stair[1])}
        sources = self._dc_sources(floor_stairs)
        if not sources:
            return []

        rows = []
        for passage_id, passage in self._spatial.records(self.p_data, self.f_poly):
            passage_label, passage_polygon, centerline = passage
            if not self.f_poly.covers(passage_polygon):
                continue
            vertices = dict.fromkeys(tuple(xy[:2]) for xy in centerline.get_points())
            center_points = [Point(xy) for xy in vertices]
            if not center_points:
                continue

            best_distance = None
            best_stairs = ()
            for source, stair_ids in sources:
                distance = self._dc_distance(source, center_points)
                if distance is not None and (best_distance is None or distance < best_distance):
                    best_distance = distance
                    best_stairs = stair_ids
            if best_distance is None:
                continue

            # For doors with no associated stair, use the stair nearest the passage.
            stair_id = min(best_stairs or floor_stairs,
                           key=lambda sid: passage_polygon.distance(floor_stairs[sid][1]), default=None)
            rows.append({
                "BLDG_ID": self.b_id,
                "BLDG_LABEL": self.b_name,
                "FLOOR_ID": self.f_id,
                "FLOOR_LABEL": self.f_name,
                "STAIR_ID": stair_id,
                "STAIR_LABEL": floor_stairs[stair_id][0] if stair_id is not None else None,
                "PASSAGE_ID": passage_id,
                "PASSAGE_LABEL": passage_label,
                "DC_DISTANCE": str(round(best_distance, 2)),
            })
        return rows

class ExistingFBFloor:
    def __init__(self,b_id,b_name,f_id,f_name,f_poly,
                 ftower,stair,lift,accessuse,fshaft,
                 fdoor,fcmd,compart,ffinst,phouse,mhole,
                 jfan,efan,afan,residir,flrdir,
                 sp_ls_propwork,sp_ls_fdway,rarea,railing,stair_pum,fdopening_data,passage, spatial_index=None):
        self.b_id = b_id
        self.b_name = b_name
        self.f_id = f_id
        self.f_name = f_name
        self.f_poly = f_poly
        self.ftower = ftower
        self.stair = stair
        self.lift = lift
        self.accessuse = accessuse
        self.fshaft = fshaft
        self.fdoor = fdoor
        self.fcmd=fcmd
        self.compart=compart
        self.ffinst = ffinst
        self.phouse=phouse
        self.mhole=mhole
        self.jfan=jfan
        self.efan=efan
        self.afan=afan
        self.residir=residir
        self.flrdir=flrdir
        self.sp_ls_propwork = sp_ls_propwork
        self.sp_ls_fdway = sp_ls_fdway
        self.rarea = rarea
        self.railing = railing
        self.stair_pum=stair_pum
        self.fdopening_data=fdopening_data
        self.passage = passage
        self._spatial = spatial_index if spatial_index is not None else _FFIDataIndex()

    def PolygonContainPoint(self,poly, point):
        try:
            return poly.contains(point) or round( poly.distance(point), 1) == 0.0
        except Exception:
            logging.error(traceback.print_exc())

    def PolygonContainPolygon(self, poly1, poly2):
        try:
            return poly1.contains(poly2) or round(poly1.distance(poly2), 1) == 0.0
        except Exception:
            logging.error(traceback.print_exc())

    def PolygonContainLine(self, poly, line):
        try:
            return poly.contains(line) or round( poly.distance(line), 1) == 0.0
        except Exception:
            logging.error(traceback.print_exc())

    def RAreaTouchPass_ToucheFT(self,rarea_values):

        rarea_polygon = rarea_values[1]

        connected_passages = []
        for pass_id, pass_values in self._spatial.records(self.passage, rarea_polygon, padding=0.3):
            passage_polygon = pass_values[1]
            if rarea_polygon.distance(passage_polygon) < 0.2:
                connected_passages.append(pass_id)

        new_passage_data = set()
        cpassage_id = connected_passages[:]  # initial passages

        while cpassage_id:
            current_pass_id = cpassage_id.pop()
            if current_pass_id in new_passage_data:
                continue
            new_passage_data.add(current_pass_id)

            current_pass_polygon = self.passage[current_pass_id][1]

            # Directly check if this passage touches a fire tower
            for ft_id, ft_values in self._spatial.records(self.ftower, current_pass_polygon, padding=0.4):
                ft_polygon = ft_values[1]
                if current_pass_polygon.distance(ft_polygon) < 0.3:
                    return "Yes"

            # Otherwise, add passages connected to this passage
            for other_pass_id, other_pass_values in self._spatial.records(self.passage, current_pass_polygon, padding=0.4):
                if other_pass_id == current_pass_id:
                    continue
                other_pass_polygon = other_pass_values[1]
                if current_pass_polygon.distance(other_pass_polygon) < 0.2:
                    cpassage_id.append(other_pass_id)

        # ------------------------------------------------------------------
        # rule 1: Check if Refuge Area connects to Fire Tower WITH a Door
        # ------------------------------------------------------------------
        for ft_id, ft_values in self.ftower.items():
            ft_polygon = ft_values[1]
            has_connecting_door = False
            # Verify if there's a door sitting on this intersection point
            for _, fd_values in self._spatial.records(self.fdoor, ft_polygon, padding=0.2):
                fd_label = fd_values[0].lower().replace(" ", "")
                if "door" in fd_label or "exit" in fd_label:
                    door_point = fd_values[1]

                    if rarea_polygon.distance(door_point) <= 0.1 and ft_polygon.distance(door_point) <= 0.1:
                        has_connecting_door = True
                        break

            if has_connecting_door:
                return "Yes"

        # # ------------------------------------------------------------------
        # # FALLBACK 2: If no door is found, check if they are directly touching anyway
        # # ------------------------------------------------------------------
        # for ft_id, ft_values in self.ftower.items():
        #     ft_polygon = ft_values[1]
        #
        #     if rarea_polygon.touches(ft_polygon) or rarea_polygon.distance(ft_polygon) <= 0.101:
        #         # Door condition wasn't met, but they directly touch/connect layout-wise
        #         return "Yes"

        # If all corridor tracking, door tracking, and direct touching rules fail completely
        return "No"

    def RAreaTouchesRailing(self,*args):
        railing_label = "None"
        try:
            RefugeAreaPoly=args[0]
            RailingDict=args[1]

            for Railing_ID, RailingLine in RailingDict.items():
                if self.PolygonContainLine(poly=RefugeAreaPoly,line=RailingLine[1]) or round(RefugeAreaPoly.distance(RailingLine[1]), 1) <= 0.2:
                    railing_label=RailingLine[0]
        except Exception:
            logging.error(traceback.print_exc())

        return railing_label

    def RAreaTouchesFireTower(self,*args):
        firetower_label = "None"
        try:
            RefugeAreaPoly=args[0]
            FireTowerDict=args[1]

            for FirTower_ID, FireTowerPoly in FireTowerDict.items():
                if RefugeAreaPoly.touches(FireTowerPoly[1]) == True or round(RefugeAreaPoly.distance(FireTowerPoly[1]), 1) <= 0.4:
                # if self.PolygonContainPolygon(poly1=RefugeAreaPoly,poly2=FireTowerPoly[1]):
                    firetower_label=FireTowerPoly[0]
        except Exception:
            logging.error(traceback.print_exc())
        return firetower_label

    def mv_flr2_pwork(self,*args):

        refuge_area_access = "No"
        refuge_area_exist_railing="None"
        try:
            get_quadrant = args[0]
            ra_poly = args[1]
            dist_valuesxy = args[2]
            rax, ray = ra_poly[1].exterior.coords.xy

            if get_quadrant==1:
                ra_moved_poly = [(x + dist_valuesxy[0], y + dist_valuesxy[1]) for x, y in zip(rax, ray)]
            elif get_quadrant==2:
                ra_moved_poly = [(x - dist_valuesxy[0], y - dist_valuesxy[1]) for x, y in zip(rax, ray)]
            elif get_quadrant==3:
                ra_moved_poly = [(x + dist_valuesxy[0], y - dist_valuesxy[1]) for x, y in zip(rax, ray)]
            else:
                ra_moved_poly = [(x - dist_valuesxy[0], y + dist_valuesxy[1]) for x, y in zip(rax, ray)]

            ra_moved_polygon = Polygon(ra_moved_poly)

            for fire_driveway_poly in self.sp_ls_fdway:

                if ra_moved_polygon.intersects(fire_driveway_poly[4]):
                    refuge_area_access = "yes"

            refuge_area_exist_railing = self.RAreaTouchesRailing(ra_poly[1], self.railing)

        except Exception:
            logging.error(traceback.print_exc())
        return (refuge_area_access, refuge_area_exist_railing)

    def lobby_with_fdoor(self,*args):
        try:
            lobby_polygon=args[0]
            firedoor_data=args[1]

            for firedoor in firedoor_data:

                firedoor_name=firedoor[0].lower().replace(" ","")

                if "firedoor" == firedoor_name:

                    if round(lobby_polygon.distance(firedoor[1]),1)==0.0:

                        return firedoor[0]
        except Exception:
            logging.error(traceback.print_exc())

        return "None"

    def fdoor_inside_tower(self,*args):
        list_of_firedoor = []
        firedoor_label = "None"
        try:
            fire_tower_data=args[0]
            firedoor_data=args[1]
            for firedoor_id, firedoor_data in self._spatial.records(firedoor_data, fire_tower_data[1]):

                if fire_tower_data[1].contains(firedoor_data[1]):
                    firedoor_label=firedoor_data[0]
                    list_of_firedoor.append(firedoor_data)
        except Exception:
            logging.error(traceback.print_exc())
        return firedoor_label,list_of_firedoor

    def fshaft_inside_tower(self,*args):

        list_of_fireshaft = []
        fireshaft_label="None"

        try:
            fire_tower_data=args[0]
            fireshaft_data=args[1]

            for fireshaft_id, fireshaft_data in self._spatial.records(fireshaft_data, fire_tower_data[1]):

                if fire_tower_data[1].contains(fireshaft_data[1]):
                    fireshaft_label=fireshaft_data[0]
                    list_of_fireshaft.append(fireshaft_data)

        except Exception:
            logging.error(traceback.print_exc())

        return fireshaft_label,list_of_fireshaft

    def fans_inside_compart(self, *args):
        fan_labels = []
        try:
            compart_poly = args[0]
            fan_dicts = args[1]

            for fan_id, (fan_name, fan_point) in self._spatial.records(fan_dicts, compart_poly):
                if compart_poly.contains(fan_point):
                    fan_labels.append(fan_name)

        except Exception:
            logging.error(traceback.print_exc())
        count_fan = 0
        for count in fan_labels:
            count_fan= count_fan+1
        return count_fan

    def lobby_inside_tower(self,*args):
        list_of_lobby = []
        lobby_label = "None"
        try:
            fire_tower_data=args[0]
            lobby_data=args[1]

            for lobby_id, lobby_data in self._spatial.records(lobby_data, fire_tower_data[1]):
                if "lobby" in lobby_data[0].lower().replace(" ",""):
                    if fire_tower_data[1].contains(lobby_data[1]):
                        lobby_label=lobby_data[0]
                        list_of_lobby.append([lobby_id]+lobby_data)
        except Exception:
            logging.error(traceback.print_exc())

        return lobby_label,list_of_lobby

    def lobby_with_lift(self,*args):
        try:
            lobby_polygon=args[0]
            lift_data=args[1]

            for lift in lift_data:

                if round(lobby_polygon.distance(lift[1]),1)<=0.4:

                    return lift[0].replace("\n"," ")

        except Exception:
            logging.error(traceback.print_exc())

        return "None"

    def lift_inside_tower(self, *args):
        list_of_lifts = []
        lift_label = "None"
        try:

            fire_tower_data = args[0]
            Lift_data = args[1]

            for lift_id, lift_data in self._spatial.records(Lift_data, fire_tower_data[1]):

                # if fire_tower_data[1].covers(lift_data[1]):
                if fire_tower_data[1].contains(lift_data[1]):
                    lift_label_Name = lift_data[0].replace("\n"," ")
                    lift_label = lift_label_Name
                    list_of_lifts.append(lift_data)
        except Exception:
            logging.error(traceback.print_exc())

        return lift_label, list_of_lifts

    def stair_inside_tower(self,*args):

        list_of_staircase = []
        stair_label = "None"
        stair_ID="None"
        try:
            fire_tower_data=args[0]
            Staircase_data=args[1]

            for staircase_id, staircase_data in self._spatial.records(Staircase_data, fire_tower_data[1]):

                if fire_tower_data[1].contains(staircase_data[1]):# or fire_tower_data[1].intersects(staircase_data[1]):
                # if self.PolygonContainPolygon(poly1=fire_tower_data[1], poly2=staircase_data[1]):
                    stair_label = staircase_data[0]
                    stair_ID=staircase_id
                    list_of_staircase.append(staircase_data)
        except Exception:

            logging.error(traceback.print_exc())

        return stair_label,stair_ID,list_of_staircase

    def ls_with_ofd(self,*args):
        try:
            stair_data=args[0]
            fod_data=args[1]
            for st_id,st_data in stair_data.items():

                st_name=st_data[0].lower()
                st_name = st_name.replace(" ","")
                st_name = st_name.replace("\n","")

                if st_name=="landingcleancezone":

                    for fod_id,fod in fod_data.items():

                        fod_name=fod[0].lower()
                        fod_name=fod_name.replace(" ","")
                        fod_name=fod_name.replace("\n","")

                        if fod_name=="firedooropeninginside" or fod_name=="firedooropeningoutside":

                            if round(st_data[1].distance(fod_data[1]),1)==0.0:

                               return fod[0]
        except Exception:
            logging.error(traceback.print_exc())
        return "None"

    def check_manhole(self,*args):
        manhole_label = None
        try:
            pumphouse_poly=args[0]
            manhole_d=args[1]

            for manhole_id, (manhole_name, manhole_point) in manhole_d.items():
                manhole_label=manhole_name.lower()
                manhole_label = manhole_label.replace(" ","")

                if pumphouse_poly.contains(manhole_point):
                    if "manhole" in manhole_label:

                        manhole_label= manhole_name
        except Exception:
            logging.error(traceback.print_exc())
        return manhole_label

    def check_stair_pump(self,*args):
        stair_p_label = None
        try:
            pumphouse_poly=args[0]
            stair_pump_d=args[1]

            for staircase_pump_label_id, staircase_pump_values in stair_pump_d.items():
                staircase_pump_name = staircase_pump_values[0]
                staircase_polygon = staircase_pump_values[1]
                stair_p_label=staircase_pump_name
                if round(pumphouse_poly.distance(staircase_polygon),1)<=0.5:

                    stair_p_label= staircase_pump_name
        except Exception:
            logging.error(traceback.print_exc())
        return stair_p_label

    def process_phouse(self):
        lst_pump_house = list()
        try:
            for pumphouse_id,(pumphouse_name,pumphouse_poly) in self._spatial.records(self.phouse, self.f_poly):
                pumphouse_name1 = pumphouse_name.replace("/"," ")

                if self.f_poly.contains(pumphouse_poly):

                    manhole_data = self.check_manhole(pumphouse_poly, self.mhole)
                    staircase_pump_data = self.check_stair_pump(pumphouse_poly, self.stair_pum)

                    if manhole_data:
                        pumphouse_dict = dict()
                        pumphouse_dict["BLDG_ID"] = self.b_id
                        pumphouse_dict["BLDG_LABEL"] = self.b_name
                        pumphouse_dict["FLOOR_ID"] = self.f_id
                        pumphouse_dict["FLOOR_LABEl"] = self.f_name
                        pumphouse_dict["PUMPHOUSE_ID"] = pumphouse_id
                        pumphouse_dict["PUMPHOUSE_LABEL"] = pumphouse_name1
                        pumphouse_dict["PUMPHOUSE_EXIST_MANHOLE"] = manhole_data

                        lst_pump_house.append(pumphouse_dict)

                    if staircase_pump_data:
                        pumphouse_dict = dict()
                        pumphouse_dict["BLDG_ID"] = self.b_id
                        pumphouse_dict["BLDG_LABEL"] = self.b_name
                        pumphouse_dict["FLOOR_ID"] = self.f_id
                        pumphouse_dict["FLOOR_LABEl"] = self.f_name
                        pumphouse_dict["PUMPHOUSE_ID"] = pumphouse_id
                        pumphouse_dict["PUMPHOUSE_LABEL"] = pumphouse_name1
                        pumphouse_dict["PUMPHOUSE_EXIST_MANHOLE"] = staircase_pump_data
                        lst_pump_house.append(pumphouse_dict)

        except Exception:
            logging.error(traceback.print_exc())

        return lst_pump_house

    def Dir_Match_Quadrant(self,floorresidircle:tuple,propresidircle:tuple):
        try:
            DirREFCircleNumpy = np.array([propresidircle,floorresidircle])
            MaxFromBothCenterPoint = DirREFCircleNumpy.max(axis=0)
            MinFromBothCenterPoint = DirREFCircleNumpy.min(axis=0)
            DistancefromBoth = MaxFromBothCenterPoint - MinFromBothCenterPoint

            # First Quadrant (++) Matching
            FloorCenterFirstQuadrant = [round(floorresidircle[0] + DistancefromBoth[0], 3),
                                        round(floorresidircle[1] + DistancefromBoth[1], 3)]

            # Second Quadrant(--) Matching
            FloorCenterSecondQuadrant = [round(floorresidircle[0] - DistancefromBoth[0], 3),
                                         round(floorresidircle[1] - DistancefromBoth[1], 3)]

            # Third Quadrant(+-) Matching
            FloorCenterThirdQuadrant = [round(floorresidircle[0] + DistancefromBoth[0], 3),
                                        round(floorresidircle[1] - DistancefromBoth[1], 3)]

            # Fourth Quadrant(-+) Matching
            FloorCenterFourthQuadrant = [round(floorresidircle[0] - DistancefromBoth[0], 3),
                                         round(floorresidircle[1] + DistancefromBoth[1], 3)]

            DirREFCircleProposed = [round(propresidircle[0], 3),
                                    round(propresidircle[1], 3)]

            if FloorCenterFirstQuadrant == DirREFCircleProposed:
                return 1,DistancefromBoth
            elif FloorCenterSecondQuadrant == DirREFCircleProposed:
                return 2,DistancefromBoth
            elif FloorCenterThirdQuadrant == DirREFCircleProposed:
                return 3,DistancefromBoth
            elif FloorCenterFourthQuadrant == DirREFCircleProposed:
                return 4,DistancefromBoth
        except Exception:
            logging.error(traceback.print_exc())
        return 0

    def PWorkContainDirRefCircle(self, *args):
        residential, floors, outline = args
        centers = []
        try:
            for layer in (residential, floors):
                for point, circles in self._spatial.direction_references(layer, outline):
                    if outline.contains(point):
                        centers.append(circles[0])
        except Exception:
            logging.error(traceback.print_exc())
        return centers

    def ra_exist_fd_ft(self,InsideFloorDirCircle):

        list_of_radict=[]
        try:

            for sp_propwork in self.sp_ls_propwork:
                prop_label = sp_propwork[3]
                prop_Poly = sp_propwork[4]

                filter_b_label=self.b_name.lower().replace(" ","")
                filter_prop_label=prop_label.lower().replace(" ","")

                if filter_b_label == filter_prop_label:

                    RefugeArea_Data = self.RAreaContainsFloor(self.rarea,  self.f_poly)

                    FireTower_Data = self.FTowerContainsFloor(self.ftower,  self.f_poly)

                    if RefugeArea_Data:

                        # A proposed outline is reused across all floors of this building.
                        cache = self._spatial.proposed_directions
                        if prop_Poly not in cache:
                            cache[prop_Poly] = self.PWorkContainDirRefCircle(
                                self.residir, self.flrdir, prop_Poly)
                        InsideProposedDirCircle = cache[prop_Poly]
                        if len(InsideProposedDirCircle)==0:
                            logging.warning("Missing Both Direction REF Circle From Siteplan")
                        elif len(InsideProposedDirCircle)==1:
                            logging.warning("Missing ResiBUAOutline/Floor Direction REF Circle From Siteplan")

                        if len(InsideFloorDirCircle)==0:
                            logging.warning("Missing Both Direction REF Circle From Floor Plan")
                        elif len(InsideFloorDirCircle)==1:
                            logging.warning("Missing ResiBUAOutline/Floor Direction REF Circle From Floor")

                        propresidcle_pts = (
                        round(InsideProposedDirCircle[0][0], 3), round(InsideProposedDirCircle[0][1], 3))

                        floorresidcle_pts = (round(InsideFloorDirCircle[0][0], 3), round(InsideFloorDirCircle[0][1], 3))

                        getQuadrant, dist_valuesxy = self.Dir_Match_Quadrant(floorresidircle=floorresidcle_pts,
                                                                                      propresidircle=propresidcle_pts)

                        for ra_id, ra_poly in RefugeArea_Data.items():
                            RefuseArea_Name = ra_poly[0].replace("\n"," ")
                            refugearea_exist_firetower = self.RAreaTouchesFireTower(ra_poly[1], FireTower_Data)
                            rarea_decdor_ft = self.RAreaTouchPass_ToucheFT(ra_poly)
                            ra_dict={"BLDG_ID": self.b_id,
                            "BLDG_LABEL":self.b_name,
                            "FLOOR_ID":self.f_id,
                            "FLOOR_LABEL":self.f_name,
                            "REFUGE_AREA_ID":ra_id,
                            "REFUGE_AREA_LABEL":RefuseArea_Name,
                            "REFUGE_AREA":str(round(ra_poly[1].area, 2)),
                            "REFUGE_AREA_TOUCH_FIRE_TOWER":refugearea_exist_firetower}


                            ra_access="No"
                            ra_ex_rling="None"
                            if getQuadrant == 1:
                                logging.info("First Quadrant")

                                ra_access,ra_ex_rling = self.mv_flr2_pwork(1, ra_poly,dist_valuesxy,
                                                                                FireTower_Data)

                            elif getQuadrant == 2:
                                logging.info("Second Quadrant")
                                ra_access,ra_ex_rling = self.mv_flr2_pwork( 2, ra_poly,dist_valuesxy,
                                                                                FireTower_Data)
                            elif getQuadrant == 3:
                                logging.info("Third Quadrant")

                                ra_access,ra_ex_rling = self.mv_flr2_pwork( 3, ra_poly,dist_valuesxy,
                                                                                FireTower_Data)
                            elif getQuadrant == 4:
                                logging.info("Fourth Quadrant")

                                ra_access,ra_ex_rling = self.mv_flr2_pwork( 4, ra_poly,dist_valuesxy,
                                                                                FireTower_Data)
                            else:
                                logging.info("Not Matching Quadrant")

                            ra_dict["REFUGE_AREA_TOUCH_FIRE_DRIVEWAY"] = ra_access
                            ra_dict["RAILING_TOUCH_FIRE_DRIVEWAY"] = ra_ex_rling
                            ra_dict["REFUGE_AREA_DIRECT_ACCESS_TO_FIRE_TOWER"] = rarea_decdor_ft
                            list_of_radict.append(ra_dict)

        except Exception:
            logging.error(traceback.print_exc())
        return list_of_radict

    def FContainDirRefCircle(self):
        return self.PWorkContainDirRefCircle(self.residir, self.flrdir, self.f_poly)

    def FTowerContainsFloor(self,*args):
        InFloorFireTowerDict = dict()
        try:
            FireTowerDict=args[0]
            FloorPoly=args[1]

            for FireTower_id, FireTowerLabelPoly in self._spatial.records(FireTowerDict, FloorPoly):

                # if FloorPoly.contains(FireTowerLabelPoly[1]) or FloorPoly.touches(FireTowerLabelPoly[1]) or round(FloorPoly.distance(FireTowerLabelPoly[1]), 1) == 0.0:
                if self.PolygonContainPolygon(poly1=FloorPoly,poly2=FireTowerLabelPoly[1]):

                    InFloorFireTowerDict[FireTower_id]=FireTowerLabelPoly
        except Exception:
            logging.error(traceback.print_exc())

        return InFloorFireTowerDict

    def process_compart(self):

        lst_compart=[]
        try:
            for compart_id,(comp_name,cpmpart_poly) in self._spatial.records(self.compart, self.f_poly):
                compart_name=comp_name.replace("\n"," ")

                if self.f_poly.contains(cpmpart_poly):

                    jetfan_label=self.fans_inside_compart(cpmpart_poly,self.jfan)
                    exhaustfan_label=self.fans_inside_compart(cpmpart_poly,self.efan)
                    airfan_label=self.fans_inside_compart(cpmpart_poly,self.afan)


                    compart_dict=dict()
                    compart_dict["BLDG_ID"]=self.b_id
                    compart_dict["BLDG_LABEl"]=self.b_name
                    compart_dict["FLOOR_ID"]=self.f_id
                    compart_dict["FLOOR_LABEL"]=self.f_name
                    compart_dict["COMPARTMENTATION_ID"]=compart_id
                    compart_dict["COMPARTMENTATION_LABEL"]=compart_name
                    compart_dict["COMPARTMENTATION_EXIST_JETFAN"]=str(jetfan_label)
                    compart_dict["COMPARTMENTATION_EXIST_EXHAUSTFAN"]=str(exhaustfan_label)
                    compart_dict["COMPARTMENTATION_EXIST_AIRFAN"]= str(airfan_label)
                    lst_compart.append(compart_dict)


        except Exception:
            logging.error(traceback.print_exc())
        return lst_compart

    def process_ftower(self):

        fire_tower_list=[]
        try:
            for fire_tower_id, fire_tower_data in self._spatial.records(self.ftower, self.f_poly):

                if self.f_poly.contains(fire_tower_data[1]):

                    FTDict = dict()
                    FTDict["BLDG_ID"] = self.b_id
                    FTDict["BLDG_LABEL"] = self.b_name
                    FTDict["FLOOR_ID"] = self.f_id
                    FTDict["FLOOR_LABEl"] = self.f_name
                    FTDict["TOWER_ID"] = fire_tower_id
                    FTDict["TOWER_LABEL"] = fire_tower_data[0]
                    FTDict["TOWER_EXIST_STAIRCASE_ID"] = "None"
                    FTDict["TOWER_EXIST_STAIRCASE"] ="None"
                    FTDict["TOWER_EXIST_LIFT"] ="None"
                    FTDict["TOWER_EXIST_LOBBY"] ="None"
                    FTDict["TOWER_EXIST_FIRE_SHAFT"] ="None"
                    FTDict["LOBBY_ACCESS_FIRE_DOOR_OPENING"] ="None"
                    FTDict["LOBBY_ID"] = "None"
                    FTDict["LOBBY_LABEL"] = "None"
                    FTDict["STAIRCASE_DOOR_LABEL"] = "None"
                    FTDict["LOBBY_EXIST_LIFT"] = "None"
                    FTDict["LOBBY_TO_STAIRCASE_ACCESS"] = "None"
                    FTDict["STAIRCASE_TOUCH_OPENING_FIRE_DOOR"]="None"
                    FTDict["LOBBY_TO_STAIRCASE_DIRECT_ACCESS"]="None"
                    FTDict["STAIRCASE_LANDING_CLEARANCE_ZONE_IN_FIRE_TOWER"]="None"

                    staircase_label,stair_id,staircase_inside_tower = self.stair_inside_tower(fire_tower_data, self.stair)

                    FTDict["TOWER_EXIST_STAIRCASE_ID"] = stair_id
                    FTDict["TOWER_EXIST_STAIRCASE"] = staircase_label

                    lift_label,lifts_inside_tower = self.lift_inside_tower(fire_tower_data, self.lift)

                    FTDict["TOWER_EXIST_LIFT"] = lift_label

                    lobby_label,lobby_inside_tower = self.lobby_inside_tower(fire_tower_data, self.accessuse)

                    FTDict["TOWER_EXIST_LOBBY"] = lobby_label

                    fireshaft_label,fireshaft_inside_tower = self.fshaft_inside_tower(fire_tower_data, self.fshaft)

                    FTDict["TOWER_EXIST_FIRE_SHAFT"] = fireshaft_label

                    firedoor_label,firedoor_inside_tower = self.fdoor_inside_tower(fire_tower_data, self.fdoor)

                    FTDict["FIRE_DOOR_OPENING"] = firedoor_label

                    stair_touch_fod=self.ls_with_ofd(self.stair,self.fdoor)

                    if stair_touch_fod!="None":

                        FTDict["STAIR_TOUCH_OPENING_FIRE_DOOR"] = stair_touch_fod

                    if len(lobby_inside_tower)>0 and not None:

                        for lobby in lobby_inside_tower:

                            lobby_with_firedoor = self.lobby_with_fdoor(lobby[2], firedoor_inside_tower)

                            lobby_with_lift = self.lobby_with_lift(lobby[2], lifts_inside_tower)

                            FTDict["LOBBY_ID"] = lobby[0]
                            FTDict["LOBBY_LABEL"] = lobby[1]
                            FTDict["STAIR_DOOR_LABEL"] = lobby_with_firedoor
                            FTDict["LOBBY_EXIST_LIFT"] = lobby_with_lift

                    fd_with_lobby = 0
                    fd_with_stair = 0
                    fd_label="None"
                    for fd in firedoor_inside_tower:

                        fd_polygon = fd[1]
                        for lobby in lobby_inside_tower:

                            lobby_polygon = lobby[2]
                            if round(fd_polygon.distance(lobby_polygon), 1) == 0.0:
                                fd_with_lobby += 1

                        for stair in staircase_inside_tower:

                            stair_polygon = stair[1]
                            if round(fd_polygon.distance(stair_polygon), 1) == 0.0:

                                fd_with_stair += 1
                        fd_label=fd[0]

                    if fd_with_lobby > 0 and fd_with_stair > 0:
                        FTDict["LOBBY_TO_STAIRCASE_ACCESS"] = fd_label

                    # ---------------------------------------------------
                    # Check direct Lobby <-> Staircase access
                    # ---------------------------------------------------
                    lobby_stair_touch = False

                    for lobby in lobby_inside_tower:
                        lobby_polygon = lobby[2]

                        for stair in staircase_inside_tower:
                            stair_polygon = stair[1]

                            if round(lobby_polygon.distance(stair_polygon), 1) == 0.0:
                                lobby_stair_touch = True
                                break

                        if lobby_stair_touch:
                            break

                    FTDict["LOBBY_TO_STAIRCASE_DIRECT_ACCESS"] = ("Yes" if  lobby_stair_touch else "No")
                    if staircase_inside_tower and len(staircase_inside_tower[0]) > 3:
                        FTDict["STAIRCASE_LANDING_CLEARANCE_ZONE_IN_FIRE_TOWER"] = "Yes" if staircase_inside_tower[0][3] >= 4 else "No"
                    else:
                        FTDict["STAIRCASE_LANDING_CLEARANCE_ZONE_IN_FIRE_TOWER"] = "No"


                    fire_tower_list.append(FTDict)


        except Exception:
            logging.error(traceback.print_exc())
        return fire_tower_list

    def process_fcmd(self):
        list_fcmd = []
        try:
            for fireCMDC_id, fireCMDC in self._spatial.records(self.fcmd, self.f_poly):

                if self.f_poly.contains(fireCMDC[1]):

                    fireCMDC_dict = {
                        "BLDG_ID": self.b_id,
                        "BLDG_LABEL": self.b_name,
                        "FLOOR_ID": self.f_id,
                        "FLOOR_LABEL": self.f_name,
                        "FCMDC_ID": fireCMDC_id,
                        "FCMDC_LABEL": fireCMDC[0],
                        "FCMDC_EXISTS_CCTV_MONITER": "None",
                        "FCMDC_EXISTS_EVACUVATION_MAP": "None",
                        "FCMDC_EXISTS_FIRSTAIDBOX": "None",
                        "FCMDC_EXISTS_FACP_PANEL": "None",
                        "FCMDC_EXISTS_FFT": "None",
                        "FCMDC_EXISTS_SPEAKER": "None",
                        "FCMDC_EXISTS_PA_CONSOLE": "None",
                        "FCMDC_EXISTS_EL": "None",
                        "FCMDC_EXISTS_FIRE_DOOR": "None",
                        "FIRE_DOOR_ID": "None",
                        "FIRE_DOOR_LABEL": "None",
                        "FIRE_DOOR_OPENING": "None",
                    }

                    for firefighting_id, FireFighting in self._spatial.records(self.ffinst, fireCMDC[1]):
                        ff_name = FireFighting[0].lower().replace(" ", "").replace("\n", "")
                        FireFighting_Name = FireFighting[0].replace("\n", " ")

                        if "cctvmonitor" == ff_name and round(fireCMDC[1].distance(FireFighting[1]), 1) == 0.0:
                            fireCMDC_dict["FCMDC_EXISTS_CCTV_MONITER"] = FireFighting_Name
                        elif "evacuationmap" == ff_name and round(fireCMDC[1].distance(FireFighting[1]), 1) == 0.0:
                            fireCMDC_dict["FCMDC_EXISTS_EVACUVATION_MAP"] = FireFighting_Name
                        elif "firstaidbox" == ff_name and round(fireCMDC[1].distance(FireFighting[1]), 1) == 0.0:
                            fireCMDC_dict["FCMDC_EXISTS_FIRSTAIDBOX"] = FireFighting_Name
                        elif "facppanel" == ff_name and round(fireCMDC[1].distance(FireFighting[1]), 1) == 0.0:
                            fireCMDC_dict["FCMDC_EXISTS_FACP_PANEL"] = FireFighting_Name
                        elif "fft" == ff_name and round(fireCMDC[1].distance(FireFighting[1]), 1) == 0.0:
                            fireCMDC_dict["FCMDC_EXISTS_FFT"] = "Electronic Talk Back System"
                        elif "speaker" == ff_name and round(fireCMDC[1].distance(FireFighting[1]), 1) == 0.0:
                            fireCMDC_dict["FCMDC_EXISTS_SPEAKER"] = FireFighting_Name
                        elif "paconsole" == ff_name and round(fireCMDC[1].distance(FireFighting[1]), 1) == 0.0:
                            fireCMDC_dict["FCMDC_EXISTS_PA_CONSOLE"] = FireFighting_Name
                        elif "el" == ff_name and round(fireCMDC[1].distance(FireFighting[1]), 1) == 0.0:
                            fireCMDC_dict["FCMDC_EXISTS_EL"] = "Emergency Light"

                    for firedoor_id, firedoor in self._spatial.records(self.fdoor, fireCMDC[1]):
                        firedoor_name = firedoor[0].lower().replace(" ", "").replace("\n", "")
                        if "firedoor" == firedoor_name and round(fireCMDC[1].distance(firedoor[1]), 1) == 0.0:
                            fireCMDC_dict["FCMDC_EXISTS_FIRE_DOOR"] = firedoor[0]

                    for fd_id, firepoly in self._spatial.records(self.fdopening_data, fireCMDC[1]):
                        FireLabel = firepoly[0].replace("\n", " ")
                        if self.PolygonContainPolygon(poly1=fireCMDC[1], poly2=firepoly[1]):

                            if fireCMDC[1].contains(firepoly[2]):

                                opening = "Inside"
                            else:
                                opening = "Outside"

                            fireCMDC_dict.update({
                                'FIRE_DOOR_ID': fd_id,
                                'FIRE_DOOR_LABEL': FireLabel,
                                'FIRE_DOOR_OPENING': opening,
                            })

                    list_fcmd.append(fireCMDC_dict)

        except Exception:
            logging.error(traceback.print_exc())
        return list_fcmd

    def RAreaContainsFloor(self, *args):
        InFloorRefugeAreaDict = dict()
        try:

            RefugeAreaDict=args[0]
            FloorPoly=args[1]

            for RefugeArea_id, RefugeAreaLabelPoly in self._spatial.records(RefugeAreaDict, FloorPoly):
                # if FloorPoly.contains(RefugeAreaLabelPoly[1]) or FloorPoly.touches(RefugeAreaLabelPoly[1]) or round(FloorPoly.distance(RefugeAreaLabelPoly[1]), 1) == 0.0:
                if self.PolygonContainPolygon(poly1=FloorPoly,poly2=RefugeAreaLabelPoly[1]):
                    if "refuge" in RefugeAreaLabelPoly[0].lower() or "refuse" in RefugeAreaLabelPoly[0].lower():
                        InFloorRefugeAreaDict[RefugeArea_id]=RefugeAreaLabelPoly
        except Exception:
            logging.error(traceback.print_exc())

        return InFloorRefugeAreaDict

    def get_fire_existing_data(self):
        logging.info(f"Processing  Fire_Tower Exists Data on {self.f_name} for {self.b_name}...")
        step49_start = time.perf_counter()
        firetower_data = self.process_ftower()
        logging.info(f"Processed Fire_Tower Exists Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f"Processing  Fire Command Centre Data on {self.f_name} for {self.b_name}...")
        step49_start = time.perf_counter()
        fcmd_data = self.process_fcmd()
        logging.info(f"Processed Fire_Command Centre Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f"Processing Pump_House Manhole Data on {self.f_name} for {self.b_name}...")
        step49_start = time.perf_counter()
        phouse_manhole_data = self.process_phouse()
        logging.info(f"Processed Pump_House Manhole Data {time.perf_counter() - step49_start:.2f} sec.")


        logging.info(f"Processing Compartmentation Exits Fan Data on {self.f_name} for {self.b_name}...")
        step49_start = time.perf_counter()
        compart_data = self.process_compart()
        logging.info(f"Processed Compartmentation Exits Fan Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f"Processing Refuge_Area Fire_Driveway Data on {self.f_name} for {self.b_name}...")
        step49_start = time.perf_counter()
        InsideFloorDirCircle = self.FContainDirRefCircle()
        refuge_area_data = self.ra_exist_fd_ft(InsideFloorDirCircle)
        logging.info(f"Processed Refuge_Area Fire_Driveway Data {time.perf_counter() - step49_start:.2f} sec.")

        return {
            "FireTower": firetower_data,
            "FCMD": fcmd_data,
            "PumpHouseManhole": phouse_manhole_data,
            "Compartmentation": compart_data,
            "RefugeArea": refuge_area_data,
        }

class WR_AND_DC:

    def __init__(self,floor_data,ffi):

        self.floor_data = floor_data
        self.ffi = ffi

    def PolygonContainPoint(self,poly, point):
        try:
            return poly.contains(point) or round( poly.distance(point), 1) == 0.0
        except Exception:
            logging.error(traceback.print_exc())

    def wrdcLabel(self,smoke_text1):

        smoke_text = smoke_text1.lower().replace(" ","")

        if smoke_text:

            if  "wr" in smoke_text:
                return "Wet Riser"
            elif "dc" in smoke_text:
                return "Down Comer"
            else:
                return None

    def _wrdc_labels(self, block, cache):
        # Standard INSERTs of the same definition and orientation have the
        # same virtual text. Translation affects membership, not the labels.
        key = None
        if type(block) is ezdxf.entities.Insert and block.doc is not None:
            dxf = block.dxf
            key = (id(block.doc), dxf.name, dxf.xscale, dxf.yscale, dxf.zscale,
                   dxf.rotation, tuple(dxf.extrusion))
            if key in cache:
                return cache[key]

        labels = []
        for child in block.virtual_entities():
            kind = child.dxftype()
            if kind not in ("TEXT", "MTEXT"):
                continue
            text = child.dxf.text if kind == "TEXT" else child.plain_text()
            if text != "":
                text = text.replace("\n", " ").replace("^J", "").replace("-", "")
                label = self.wrdcLabel(text)
                if label:
                    labels.append((label.lower().replace(" ", ""), str(text), str(label)))

        if key is not None:
            cache[key] = labels
        return labels

    def _wrdc_floor(self, floor, wanted, index, cache):
        def inserts():
            return (entity for entity in self.ffi if entity.dxftype() == "INSERT")

        # A drawing query is reusable. Keep single-pass iterators single-pass.
        if iter(self.ffi) is self.ffi:
            candidates = ((entity, None) for entity in inserts())
        else:
            candidates = index.near("wrdc_inserts", floor[4], inserts, index.insertion)

        rows = []
        for block, point in candidates:
            if point is None:
                point = index.insertion(block)
            if not self.PolygonContainPoint(poly=floor[4], point=point):
                continue

            handle = block.dxf.handle
            for kind, text, label in self._wrdc_labels(block, cache):
                if kind == wanted:
                    rows.append({
                        "BUILDING_ID": floor[0],
                        "BUILDING_NAME": floor[1],
                        "FLOOR_ID": floor[2],
                        "FLOOR_NAME": floor[3],
                        "FIRE_FIGHTING_ID": handle,
                        "FIRE_FIGHTING_NAME": text,
                        "FIRE_FIGHTING_LABEL": label,
                    })
        return rows

    def ffi_wr_data(self,floor_Data):
        return self._wrdc_floor(floor_Data, "wetriser", _FFIDataIndex(), {})

    def ffi_dc_data(self,b_id,b_name,f_id,f_name,floor_poly):
        floor = (b_id, b_name, f_id, f_name, floor_poly)
        return self._wrdc_floor(floor, "downcomer", _FFIDataIndex(), {})

    def get_wrdc(self):

        FireFittingData = []
        # Share the index and labels across selected floors of this invocation only.
        index = _FFIDataIndex()
        cache = {}

        basement_found = False
        ground_found = False

        for floor_data_ in self.floor_data:
            floor_label = floor_data_[3].lower().replace(" ", "")
            if any(fl in floor_label for fl in ("basements", "basement", "cellar")):
                basement_found = True
                wrdc_data = self._wrdc_floor(floor_data_, "wetriser", index, cache)
                FireFittingData.extend(wrdc_data)

        # If no basement/cellar → take ground floor
        if not basement_found:
            for floor_data_ in self.floor_data:
                floor_label = floor_data_[3].lower().replace(" ", "")
                if "ground" in floor_label or "stilt" in floor_label :
                    ground_found = True
                    wrdc_data = self._wrdc_floor(floor_data_, "wetriser", index, cache)
                    FireFittingData.extend(wrdc_data)

        # Preserve podium processing whenever ground/stilt was not selected, including with basements.

        if not ground_found:
            for floor_data_ in self.floor_data:
                floor_label = floor_data_[3].lower().replace(" ", "")
                if "podium" in floor_label:
                    wrdc_data = self._wrdc_floor(floor_data_, "wetriser", index, cache)
                    FireFittingData.extend(wrdc_data)

        for floor_datay in self.floor_data:

            floor_labely = floor_datay[3].lower().replace(" ", "")

            if "terrace" in floor_labely:
                wrdc_data = self._wrdc_floor(floor_datay, "downcomer", index, cache)
                FireFittingData.extend(wrdc_data)
                break

        return FireFittingData

class _TDSpatialIndex:
    """Travel Distance candidates in original DXF/dictionary order."""

    def __init__(self, pairs):
        from shapely.strtree import STRtree
        self.items = list(pairs)
        self.tree = STRtree([geom for geom, _ in self.items])

    def near(self, shape, padding=0.1):
        # This is only a broad filter. The original rounded tests decide membership.
        # Use a wider envelope than the 0.05 rounding boundary (0.205 for doors).
        if shape.is_empty or not self.items:
            return
        left, bottom, right, top = shape.bounds
        bounds = box(left - padding, bottom - padding, right + padding, top + padding)
        for i in sorted(self.tree.query(bounds)):
            yield self.items[i]


class _TravelDistanceIndex:
    """Shared only by the floors of one report. Build inside the TD error handler."""

    def __init__(self, entities):
        self.entities = entities
        self.ready = False

    def prepare(self, floor):
        if self.ready:
            return
        routes = []
        labels = []
        self.route_error = None
        for entity in self.entities:
            kind = entity.dxftype()
            if kind in ('TEXT', 'MTEXT'):
                insert = entity.dxf.insert
                labels.append((Point([insert[0], insert[1]]), entity))
            elif kind == 'LWPOLYLINE' and self.route_error is None:
                try:
                    if not entity.closed:
                        line = LineString([p[0:2] for p in entity.get_points()])
                        routes.append((line, entity.dxf.handle))
                except Exception as exc:
                    # The old loop returned rows preceding the first malformed route.
                    # Labels later in the layer still apply to those earlier routes.
                    self.route_error = (type(exc), exc.args)

        self.routes = _TDSpatialIndex(routes)
        self.labels = _TDSpatialIndex(labels)
        self.rooms = _TDSpatialIndex((value[1], key) for key, value in floor.RoomDict.items())
        self.doors = _TDSpatialIndex((value[1], key) for key, value in floor.DoorDict.items())
        self.fire_doors = _TDSpatialIndex((value[1], key) for key, value in floor.fddict.items())
        self.stairs = _TDSpatialIndex((value[1], key) for key, value in floor.stdict.items())
        self.ready = True

    def matching_labels(self, line):
        return [
            entity.dxf.text if entity.dxftype() == 'TEXT' else entity.plain_text()
            for point, entity in self.labels.near(line)
            if line.touches(point) or round(line.distance(point), 1) == 0.0
        ]


class _FireFightingPumpIndex:
    """One drawing's accessory areas, LPM pumps and overhead tanks, in DXF order."""

    def __init__(self, installations, accessories=None):
        self.installations = installations
        self.accessories = accessories
        self.ready = False

    def prepare(self):
        if self.ready:
            return
        from shapely.strtree import STRtree

        def layer(entries):
            return entries, STRtree([value[1] for _, value in entries])

        pumps, tanks = [], []
        for key, value in self.installations.items():
            label = value[0].lower().replace(" ", "")
            if label == "oht":
                tanks.append((key, value))
            elif "lpm" in label and "pump" in label:
                pumps.append((key, value))

        self.pumps = layer(pumps)
        self.tanks = layer(tanks)
        self.areas = layer(list(self.accessories.items()) if pumps and self.accessories else [])
        self.ready = True

    @staticmethod
    def near(layer, shape, padding):
        entries, tree = layer
        if not entries or shape.is_empty:
            return
        left, bottom, right, top = shape.bounds
        bounds = box(left - padding, bottom - padding, right + padding, top + padding)
        for i in sorted(tree.query(bounds)):
            yield entries[i]

    def on_floor(self, layer, floor):
        # Floor membership rounds to one decimal. Keep the original exact test
        # in the caller, including near-boundary points and crossing polygons.
        return self.near(layer, floor, 0.1)

    def near_container(self, container):
        # A gap slightly greater than 0.40 can still round to 0.40.
        return self.near(self.pumps, container, 0.41)


class _BlockTextReader:
    """Read transformed labels in block order, including every TEXT and MTEXT."""
    _simple = {"LINE", "CIRCLE", "ARC", "ELLIPSE", "LWPOLYLINE", "SOLID", "TEXT", "MTEXT", "ATTDEF"}

    def __init__(self):
        self.templates = {}
        self.label_templates = {}

    @staticmethod
    def _key(block):
        dxf = block.dxf
        return (id(block.doc), dxf.name, dxf.xscale, dxf.yscale, dxf.zscale,
                dxf.rotation, tuple(dxf.extrusion))

    @staticmethod
    def _values(children, attributes):
        for child in children:
            kind = child.dxftype()
            if kind not in ("MTEXT", "TEXT"):
                continue
            if attributes:
                attrs = child.dxfattribs()
                name = attrs.get("text") if kind == "TEXT" else child.plain_text()
                yield name, attrs.get("insert")
            else:
                name = child.dxf.text if kind == "TEXT" else child.plain_text()
                yield name, child.dxf.insert

    def labels(self, block, *, attributes=False):
        """Reuse plain text only when successive INSERTs differ solely by position."""
        if type(block) is not ezdxf.entities.Insert or block.doc is None:
            yield from self._values(self.children(block), attributes)
            return

        key = self._key(block)
        if key not in self.label_templates:
            children = self.children(block)
            templates = self.templates.get(key)
            self.label_templates[key] = None
            if templates is None:
                yield from self._values(children, attributes)
                return

            labels = list(self._values(children, attributes))
            # A standard positive, planar transform maps TEXT insertion points
            # directly to world coordinates. Leave other coordinate systems to ezdxf.
            dxf = block.dxf
            if (dxf.xscale > 0 and dxf.yscale > 0 and tuple(dxf.extrusion) == (0, 0, 1)
                    and all(tuple(e.dxf.extrusion) == (0, 0, 1) for e in templates)):
                matrix = block.matrix44()
                if all(pos is not None and tuple(matrix.transform(e.dxf.insert)) == tuple(pos)
                       for e, (_, pos) in zip(templates, labels)):
                    self.label_templates[key] = [(name, e.dxf.insert)
                                                 for e, (name, _) in zip(templates, labels)]
            yield from labels
            return

        records = self.label_templates[key]
        if records is None:
            yield from self._values(self.children(block), attributes)
        elif records:
            matrix = block.matrix44()
            for name, position in records:
                yield name, matrix.transform(position)

    def children(self, block):
        if type(block) is not ezdxf.entities.Insert or block.doc is None:
            return block.virtual_entities()

        key = self._key(block)
        if key not in self.templates:
            # Validate the first instance with ezdxf. Nested/complex blocks always
            # use its full expansion, as they can generate additional labels.
            layout = block.block()
            self.templates[key] = None
            if layout is None or any(e.dxftype() not in self._simple for e in layout):
                return block.virtual_entities()
            templates = [e for e in layout if e.dxftype() in ("TEXT", "MTEXT")]
            labels = [e for e in block.virtual_entities() if e.dxftype() in ("TEXT", "MTEXT")]
            if len(labels) == len(templates):
                self.templates[key] = templates
            return labels

        templates = self.templates[key]
        if templates is None:
            return block.virtual_entities()
        try:
            # Translation is different for each INSERT. Apply its full transform
            # to fresh copies so rotations, extrusion and block base points survive.
            matrix = block.matrix44()
            labels = []
            for template in templates:
                child = template.copy()
                child.transform(matrix)
                labels.append(child)
            return labels
        except Exception:
            return block.virtual_entities()


class _SprinklerLayer:
    """Spatial candidates in source order. The caller still tests exact containment."""

    def __init__(self, pairs):
        from shapely.strtree import STRtree
        self.items = list(pairs)
        self.tree = STRtree([geom for geom, _ in self.items])

    def near(self, polygon):
        if not self.items or polygon.is_empty:
            return
        # Include near misses accepted by the original one-decimal distance test.
        left, bottom, right, top = polygon.bounds
        bounds = box(left - 0.1, bottom - 0.1, right + 0.1, top + 0.1)
        for i in sorted(self.tree.query(bounds)):
            yield self.items[i]

    @classmethod
    def candidates(cls, layers, key, polygon, pairs):
        if key not in layers:
            try:
                layers[key] = cls(pairs())
            except Exception:
                # Replay malformed data in order so the original error handlers
                # keep the valid entries preceding the first bad record.
                layers[key] = None
        layer = layers[key]
        return pairs() if layer is None else layer.near(polygon)

    @staticmethod
    def labels(blocks, reader=None):
        if reader is None:
            reader = _BlockTextReader()
        for block in blocks:
            for name, position in reader.labels(block):
                yield Point(position[0], position[1]), name


class _FFIDataIndex:
    """Spatial candidates for one report, returned in drawing order."""

    def __init__(self):
        self.layers = {}
        self.installation_texts = {}
        self._record_sources = {}
        self.proposed_directions = {}

    @staticmethod
    def insertion(entity):
        pos = entity.dxf.insert
        return Point([pos[0], pos[1]])

    def near(self, key, shape, source, geometry, padding=0.1):
        if key not in self.layers:
            try:
                from shapely.strtree import STRtree
                entries = [(item, geometry(item)) for item in source()]
                self.layers[key] = entries, STRtree([geom for _, geom in entries])
            except Exception:
                # Preserve the original scan and partial results on malformed data.
                self.layers[key] = None

        layer = self.layers[key]
        if layer is None:
            for item in source():
                yield item, None
            return

        entries, tree = layer
        if not entries or shape.is_empty:
            return
        # The exact predicates below also accept distances rounding to 0.0.
        left, bottom, right, top = shape.bounds
        bounds = box(left - padding, bottom - padding, right + padding, top + padding)
        for i in sorted(tree.query(bounds)):
            yield entries[i]

    def records(self, records, shape, column=1, padding=0.1):
        """Narrow a stable report dictionary before the caller's exact predicate."""
        key = ("records", id(records), column)
        self._record_sources[key] = records
        def geometry(item):
            value = item[1]
            return value if column is None else value[column]

        for item, _ in self.near(key, shape, records.items, geometry, padding):
            yield item

    def direction_references(self, layer, outline):
        def source():
            for block in layer:
                point = self.insertion(block)
                centers = [(e.dxf.center.x, e.dxf.center.y)
                           for e in block.virtual_entities() if e.dxftype() == "CIRCLE"]
                yield point, centers

        key = ("direction_references", id(layer))
        self._record_sources[key] = layer
        for record, _ in self.near(key, outline, source, lambda item: item[0]):
            yield record

    def texts(self, entities, polygon):
        for entity, _ in self.near("labels", polygon, lambda: entities, self.insertion):
            yield entity

    def pipes(self, entities, floor, *, header=False):
        # Reconstruct each line or polygon once. A malformed entity makes near()
        # replay the source in order, preserving the original partial results.
        def segments():
            for entity in entities:
                kind = entity.dxftype()
                if kind == "LINE":
                    start, end = entity.dxf.start, entity.dxf.end
                    shape = LineString([(start.x, start.y), (end.x, end.y)])
                elif kind == "LWPOLYLINE":
                    if header and entity.closed:
                        continue
                    points = [p[0:2] for p in entity.get_points()]
                    shape = Polygon(points) if entity.closed else LineString(points)
                else:
                    continue
                yield entity, shape

        key = "header_pipes" if header else "fire_pipes"
        for item, _ in self.near(key, floor, segments, lambda item: item[1]):
            yield item

    def on_floor(self, entities, floor):
        def source():
            return (e for e in entities if e.dxftype() in ("TEXT", "MTEXT", "INSERT"))

        return self.near("installations", floor, source, self.insertion)

    def areas_near(self, areas, shape):
        for value, _ in self.near("areas", shape, areas.values, lambda value: value[2]):
            yield value[2]


class FBFloor:

    def __init__(self,b_id,b_name,f_id,f_name,f_poly,f_pid,filter_pd,terrace_dict,lddata,
                 ffid1,ffi,hpipe,fp_entities,
                 t_distance,fddict,mlpdict,cmpdict,ausedict,pdict,
                 ftdict,stdict,ldict,fwdict,sprinkler,fcdict,fsdict,
                 ffidict,bbuadct,venti_data,void_data,accossory_data,staircase_data,lift_data,
                 firefittingInstallation_data,DoubleHeight_data,
                 stair_in_resi_comm_ind_spe_terr ,stair_in_poduim_parking,LiftDoorDict,RoomDict,DoorDict,
                 sprinkler_layers=None, ffi_index=None):

        self.b_id=b_id
        self.b_name=b_name
        self.f_id=f_id
        self.f_name=f_name
        self.f_poly=f_poly
        self.f_pid=f_pid
        self.filter_pd=filter_pd
        self.terrace_dict=terrace_dict
        self.lddata=lddata
        self.ffid1=ffid1
        self.ffi=ffi
        self._ffi_index = ffi_index if ffi_index is not None else _FFIDataIndex()
        self.hpipe=hpipe
        self.fp_entities=fp_entities
        self.t_distance=t_distance
        self.fddict=fddict
        self.mlpdict=mlpdict
        self.cmpdict=cmpdict
        self.ausedict=ausedict
        self.pdict=pdict
        self.ftdict=ftdict
        self.stdict=stdict
        self.ldict=ldict
        self.fwdict=fwdict
        self.sprinkler=sprinkler
        self._sprinkler_layers = {} if sprinkler_layers is None else sprinkler_layers
        self._sprinkler_labels = None
        self.fcdict=fcdict
        self.fsdict=fsdict
        self.ffidict=ffidict
        self.bbuadct=bbuadct
        self.ventilst=venti_data
        self.voidlst=void_data
        self.accelst=accossory_data
        self.stairlst=staircase_data
        self.liftlst=lift_data
        self.ffilst=firefittingInstallation_data
        self.dhlst=DoubleHeight_data
        self.stair_in_resi_comm_ind_spe_terr = stair_in_resi_comm_ind_spe_terr
        self.stair_in_poduim_parking = stair_in_poduim_parking
        self.LiftDoorDict = LiftDoorDict
        self.RoomDict = RoomDict
        self.DoorDict = DoorDict


    def bua_contain_data(self,shape,check_with_sh=None):

        for _, bua_poly in self._ffi_index.records(self.bbuadct, shape, column=2):

            if check_with_sh=="point":

                if self.PolygonContainPoint(poly=bua_poly[2], point=shape):

                    return True

            elif check_with_sh=="polygon":

                if self.PolygonContainPolygon(poly1=bua_poly[2], poly2=shape):

                    return True

            elif check_with_sh == "line":

                if self.PolygonContainLine(poly=bua_poly[2], line=shape):
                    return True

        return False

    def _sprinkler_areas(self, data, polygon, column=2):
        # Each drawing supplies the same dictionaries to every floor.
        def pairs():
            for item_id, value in data.items():
                yield value[column], (item_id, value)

        key = (id(data), column)
        for _, item in _SprinklerLayer.candidates(self._sprinkler_layers, key, polygon, pairs):
            yield item

    def tot_area_voidVshaftliftstairaccess(self,container_poly):
        tot_area = 0.0
        # Keep both the deduction order and rounding of each individual area.
        for data in (self.ventilst, self.voidlst, self.accelst, self.stairlst,
                     self.liftlst, self.dhlst):
            for _, values in self._sprinkler_areas(data, container_poly):
                poly = values[2]
                if container_poly.contains(poly):
                    tot_area += round(poly.area, 2)

        for _, ffi_values in self._sprinkler_areas(self.ffilst, container_poly):
            ffi_poly = ffi_values[2]
            ffi_name = ffi_values[1].lower().replace(" ","")
            if "sump" in ffi_name or "firesump" in ffi_name:
                if container_poly.contains(ffi_poly):
                    tot_area += round(ffi_poly.area, 2)

        return tot_area

    def PolygonContainPoint(self,poly, point):
        try:
            return poly.contains(point) or round( poly.distance(point), 1) == 0.0
        except Exception:
            logging.error(traceback.print_exc())

    def PolygonContainPolygon(self, poly1, poly2):

        try:
            # Try contains first
            return poly1.contains(poly2) or round(poly1.distance(poly2), 1) == 0.0

        except GEOSException:
            # Try cleaning both geometries with buffer(0)
            try:
                poly1_clean = poly1.buffer(0)
                poly2_clean = poly2.buffer(0)
                return poly1_clean.contains(poly2_clean) or round(poly1.distance(poly2), 1) == 0.0
            except GEOSException:
                return False

    def PolygonContainLine(self, poly, line):
        try:
            return poly.contains(line) or round(poly.distance(line), 1) == 0.0
        except Exception:
            logging.error(traceback.print_exc())

    def CheckParkingInCompart(self, compartment_poly, Parking_Dicts):

        cp_list = []

        for paring_id ,parinkg_Data in  Parking_Dicts.items():

            # if compartment_poly.contains(parinkg_Data[0]) == True or round(compartment_poly.distance(parinkg_Data[0]), 1) == 0.0:
            if self.PolygonContainPolygon(poly1=compartment_poly,poly2=parinkg_Data[0]):

                cp_list.append(True)

        if cp_list != [] and len(cp_list) != 0:

            return True

        else:

            return False

    def inches_to_melimeter(self, custom_mm):

        if custom_mm == 0.30:
            custom_mm = 25.406

        elif (custom_mm == 0.40):
            custom_mm = 38.10

        elif (custom_mm == 0.60):
            custom_mm = 50.81

        elif (custom_mm == 0.70):
            custom_mm = 63.51

        elif (custom_mm == 0.90):
            custom_mm = 76.21

        elif (custom_mm == 1.06):
            custom_mm = 88.92

        elif (custom_mm == 1.20):
            custom_mm = 101.62

        elif (custom_mm == 1.40):
            custom_mm = 114.32

        else:
            custom_mm = None

        return custom_mm

    def FloorContainsData(self,floor_poly):

        containerList = []
        parkingList = []

        try:

            for room_id, roomlebel_poly in self._sprinkler_areas(self.lddata, floor_poly):

                if self.PolygonContainPolygon(poly1=floor_poly, poly2=roomlebel_poly[2]):

                    containerList.append([room_id,roomlebel_poly[0],roomlebel_poly[1],roomlebel_poly[2]])

            for park_id,parklabel_poly in self._sprinkler_areas(self.filter_pd, floor_poly, column=0):

                if self.PolygonContainPolygon(poly1=floor_poly, poly2=parklabel_poly[0]):

                    parkingList.append([park_id ,parklabel_poly[2],parklabel_poly[1],parklabel_poly[0]])

            # for terr_id, terrlabel_poly in self.terrace_dict.items():
            #
            #     if self.PolygonContainPolygon(poly1=floor_poly, poly2=terrlabel_poly[1]):
            #
            #         terraceList.append([terr_id ,terrlabel_poly[0],terrlabel_poly[1]])


        except Exception:
            logging.error(traceback.print_exc())

        return containerList, parkingList

    def FFInstallaionLabel(self,smoke_text1):

        smoke_text = smoke_text1.lower().replace(" ","")
        if("jetfan" not in smoke_text and "airflow" not in smoke_text and "0.5m/s" not in smoke_text
                and "0.6m/s" not in smoke_text and "0.7m/s" not in smoke_text and "0.8/ms" not in smoke_text
                and "0.9m/s" not in smoke_text and "1.0m/s" not in smoke_text and "freshair" not in smoke_text
                and "smokespill" not in smoke_text and "size" not in smoke_text):
            if smoke_text:

                if smoke_text == "sd":
                    return "Smoke Detector"
                elif smoke_text == "md":
                    return "Multi Detector"
                elif smoke_text == "dro":
                    return "Dry Riser Outlet"
                elif smoke_text == "dri":
                    return "Dry Riser Inlet"
                elif smoke_text == "fs":
                    return "Flow Switch"
                elif smoke_text == "hd":
                    return "Heat Detector"
                elif smoke_text == "fft":
                    return "Electronic Talk Back System"
                elif smoke_text == "mcp":
                    return "Manual Call Points"
                elif smoke_text == "mbv":
                    return "Motorize Butterfly Valve"
                elif smoke_text == "sv":
                    return "Sluice valve"
                elif smoke_text == "el":
                    return "Emergency Light"
                elif smoke_text == "speaker":
                    return "Ceiling Speaker"
                elif smoke_text == "fireexit":
                    return "Exit Signal"
                elif smoke_text == "bv":
                    return "Ball Valve For Drain"
                elif smoke_text == "2way":
                    return "2 Way Fire Bridge"
                elif smoke_text == "4way":
                    return "4 Way Fire Bridge"
                elif smoke_text == "foaminjectors":
                    return "Foam Injectors"
                elif smoke_text == "bd":
                    return "Beam Detector"
                elif smoke_text in ["dc","dc1","dc2","dc3","dc4","dc5","dc6","dc7","dc8","dc9","dc10","dc11","dc12","dc13","dc14","dc15","dc16","dc17","dc18","dc19","dc20",
                                    "wr","wr1","wr2","wr3","wr4","wr5","wr6","wr7","wr8","wr9","wr10","wr11","wr12","wr13","wr14","wr15","wr16","wr17","wr18","wr19","wr20"]:
                    return None  # or skip/ignore these
                elif smoke_text in ["e","r","chamber"]:
                    return None

                else:
                    return smoke_text1

        else:
            if "0.5m/s" in smoke_text:
                return "Jet Fan"
            elif "freshair" in smoke_text :
                return "Fresh Air"

    def FFI_Label_Block_Name(self,Block_Name):

        if Block_Name.lower().replace(" ",""):

            if "nv_firefightinginstallation" in Block_Name.lower().replace(" ",""):
                return ["Non Return valve"]
            elif "butvalve_firefightinginstallation" in Block_Name.lower().replace(" ",""):
                return ["Butterfly Valve"]
            elif "sd_firefightinginstallation" in Block_Name.lower().replace(" ",""):
                return ["Hose Reel Drum"]
            elif "wcn_firefightinginstallation" in Block_Name.lower().replace(" ",""):
                return ["Water Curtain Nozzle"]

    def checkString4AlphaDigits(self,nameOfFloor: str):

        nameOfFloor = nameOfFloor.upper()

        word2RemoveList = ['|', 'TYPICAL', 'FLOOR', 'PLAN']

        pIndex = nameOfFloor.find("|")

        if pIndex > -1:

            nameOfFloor = nameOfFloor[pIndex:].upper()

        for word2Remove in word2RemoveList:

            nameOfFloor = nameOfFloor.replace(word2Remove, "")

        # nameOfFloor_Check = re.sub(r'|\s|\t|\,|\-|\*|', '', nameOfFloor)

        nameOfFloor_Check = re.sub(r'[\s\t,\-*]', '', nameOfFloor)

        isAlpha = nameOfFloor_Check.isalpha()  # check if string is only alpha a-z

        isAlphaNum = nameOfFloor_Check.isalnum()  # check if string has digits and alpha

        isDigits = nameOfFloor_Check.isnumeric()  # only digits

        # print("check str",nameOfFloor_Check )
        # print ("  Alpha, isAlphaNum, has Digits ", isAlpha, isAlphaNum, isDigits)

        if (isDigits and isAlphaNum and not (isAlpha)):

            return "DIGITS"

        elif ((isAlpha and isAlphaNum) and not (isDigits)):

            return "ONLYTEXT"

        elif (isAlphaNum and not (isDigits and isAlpha)):

            return "ALPHANUM"
        else:

            logging.warning("unknown, default to ALPHA ")

            return "ONLYTEXT"

    def FWContainsFloor(self):

        FireWall_Data_List = []
        try:
            fname = self.f_name.lower().replace(" ", "")

            if any(fn in fname for fn in ("basement", "cellar", "basements","podium")):

                for FireTower_id, FireTower_poly in self._ffi_index.records(self.ftdict, self.f_poly):

                    # if (self.f_poly.contains(FireTower_poly[1]) or self.f_poly.touches(FireTower_poly[1]) or round(self.f_poly.distance(FireTower_poly[1]), 1) == 0.0):
                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=FireTower_poly[1]):

                        for FireWall_id, FireWall_poly in self._ffi_index.records(self.fwdict, FireTower_poly[1]):


                            # if (FireTower_poly[1].contains(FireWall_poly[1]) or FireTower_poly[1].touches(FireWall_poly[1]) or round(FireTower_poly[1].distance(FireWall_poly[1]), 1) == 0.0):
                            if self.PolygonContainPolygon(poly1=FireTower_poly[1], poly2=FireWall_poly[1]):
                                if "barrier" in FireWall_poly[0].lower().replace(" ",""):
                                    continue

                                blockbua_inside_Floor = False

                                for blockbua_id, blockbua_value in self._ffi_index.records(self.bbuadct, self.f_poly, column=2):

                                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=blockbua_value[2]):
                                        bua_zone_contain = self.bua_contain_data(FireWall_poly[1], "polygon")

                                        if bua_zone_contain:



                                            Fire_wall_dict = dict()

                                            Fire_wall_dict["BUILDING_ID"] = self.b_id
                                            Fire_wall_dict["BUILDING_NAME"] = self.b_name
                                            Fire_wall_dict["FLOOR_ID"] = self.f_id
                                            Fire_wall_dict["FLOOR_NAME"] = self.f_name
                                            Fire_wall_dict["FLOOR_AREA"] = str(0.0 if self.f_poly is None else round(self.f_poly.area,2))
                                            Fire_wall_dict['CARPETAREA_NAME'] = "None"
                                            Fire_wall_dict['CONTAINER_ID'] = FireTower_id
                                            Fire_wall_dict['CONTAINER_NAME'] = ("None" if FireTower_poly is None else FireTower_poly[0])
                                            Fire_wall_dict['CONTAINER_AREA'] = str( 0.0 if FireTower_poly is None else round(FireTower_poly[1].area, 2))
                                            Fire_wall_dict["FIREWALL_ID"] = FireWall_id
                                            Fire_wall_dict["FIREWALL_NAME"] = FireWall_poly[0]
                                            Fire_wall_dict["FIREWALL_AREA"] = str( 0.0 if FireTower_poly is None else round(FireWall_poly[1].area, 2))

                                            FireWall_Data_List.append(Fire_wall_dict)
                                        blockbua_inside_Floor = True

                                if not blockbua_inside_Floor:



                                    Fire_wall_dict = dict()

                                    Fire_wall_dict["BUILDING_ID"] = self.b_id
                                    Fire_wall_dict["BUILDING_NAME"] = self.b_name
                                    Fire_wall_dict["FLOOR_ID"] = self.f_id
                                    Fire_wall_dict["FLOOR_NAME"] = self.f_name
                                    Fire_wall_dict["FLOOR_AREA"] = str(0.0 if self.f_poly is None else round(self.f_poly.area, 2))
                                    Fire_wall_dict['CARPETAREA_NAME'] = "None"
                                    Fire_wall_dict['CONTAINER_ID'] = FireTower_id
                                    Fire_wall_dict['CONTAINER_NAME'] = ("None" if FireTower_poly is None else FireTower_poly[0])
                                    Fire_wall_dict['CONTAINER_AREA'] = str(0.0 if FireTower_poly is None else round(FireTower_poly[1].area, 2))
                                    Fire_wall_dict["FIREWALL_ID"] = FireWall_id
                                    Fire_wall_dict["FIREWALL_NAME"] = FireWall_poly[0]
                                    Fire_wall_dict["FIREWALL_AREA"] = str(0.0 if FireTower_poly is None else round(FireWall_poly[1].area, 2))

                                    FireWall_Data_List.append(Fire_wall_dict)

                for FireWall_id, FireWall_poly in self._ffi_index.records(self.fwdict, self.f_poly):

                    # if (FireTower_poly[1].contains(FireWall_poly[1]) or FireTower_poly[1].touches(FireWall_poly[1]) or round(FireTower_poly[1].distance(FireWall_poly[1]), 1) == 0.0):
                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=FireWall_poly[1]):
                        if "barrier" in FireWall_poly[0].lower().replace(" ", ""):
                            Fire_wall_dict = dict()

                            Fire_wall_dict["BUILDING_ID"] = self.b_id
                            Fire_wall_dict["BUILDING_NAME"] = self.b_name
                            Fire_wall_dict["FLOOR_ID"] = self.f_id
                            Fire_wall_dict["FLOOR_NAME"] = self.f_name
                            Fire_wall_dict["FLOOR_AREA"] = str(0.0 if self.f_poly is None else round(self.f_poly.area, 2))
                            Fire_wall_dict['CARPETAREA_NAME'] = "None"
                            Fire_wall_dict['CONTAINER_ID'] = "None"
                            Fire_wall_dict['CONTAINER_NAME'] = "None"
                            Fire_wall_dict['CONTAINER_AREA'] = "0.0"
                            Fire_wall_dict["FIREWALL_ID"] = FireWall_id
                            Fire_wall_dict["FIREWALL_NAME"] = FireWall_poly[0]
                            Fire_wall_dict["FIREWALL_AREA"] =  str(round(FireWall_poly[1].area, 2)) if FireWall_poly[1] else "0.0"

                            FireWall_Data_List.append(Fire_wall_dict)

            else:

                for FireTower_id, FireTower_poly in self._ffi_index.records(self.ftdict, self.f_poly):

                    # if (self.f_poly.contains(FireTower_poly[1]) or self.f_poly.touches(FireTower_poly[1]) or round(self.f_poly.distance(FireTower_poly[1]), 1) == 0.0):
                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=FireTower_poly[1]):

                        for FireWall_id, FireWall_poly in self._ffi_index.records(self.fwdict, FireTower_poly[1]):

                            # if (FireTower_poly[1].contains(FireWall_poly[1]) or FireTower_poly[1].touches(FireWall_poly[1]) or round(FireTower_poly[1].distance(FireWall_poly[1]), 1) == 0.0):
                            if self.PolygonContainPolygon(poly1=FireTower_poly[1], poly2=FireWall_poly[1]):


                                Fire_wall_dict = dict()

                                Fire_wall_dict["BUILDING_ID"] = self.b_id
                                Fire_wall_dict["BUILDING_NAME"] = self.b_name
                                Fire_wall_dict["FLOOR_ID"] = self.f_id
                                Fire_wall_dict["FLOOR_NAME"] = self.f_name
                                Fire_wall_dict["FLOOR_AREA"] = str(0.0 if self.f_poly is None else round(self.f_poly.area,2))
                                Fire_wall_dict['CARPETAREA_NAME'] = "None"
                                Fire_wall_dict['CONTAINER_ID'] = FireTower_id
                                Fire_wall_dict['CONTAINER_NAME'] = ("None" if FireTower_poly is None else FireTower_poly[0])
                                Fire_wall_dict['CONTAINER_AREA'] = str( 0.0 if FireTower_poly is None else round(FireTower_poly[1].area, 2))
                                Fire_wall_dict["FIREWALL_ID"] = FireWall_id
                                Fire_wall_dict["FIREWALL_NAME"] = FireWall_poly[0]
                                Fire_wall_dict["FIREWALL_AREA"] = str( 0.0 if FireTower_poly is None else round(FireWall_poly[1].area, 2))

                                FireWall_Data_List.append(Fire_wall_dict)

        except Exception:
            logging.error(traceback.print_exc())
        return FireWall_Data_List

    def FSContainsFloor(self):
        rows = []
        try:
            if not self.fsdict:
                return rows
            index = getattr(self, "_ffi_index", None) or _FFIDataIndex()
            fname = self.f_name.lower().replace(" ", "")
            special = any(fn in fname for fn in ("basement", "cellar", "basements", "podium"))
            floor_area_count = None

            def insert_records():
                for entity in self.ffi:
                    if entity.dxftype() == "INSERT":
                        point = Point(entity.dxf.insert[0], entity.dxf.insert[1])
                        yield point, entity.dxf.handle, entity.dxf.name.replace(" ", "")

            def shaft_fittings(shaft):
                # Use the shaft itself, including any part beyond the floor.
                nearby = index.near("shaft_inserts", shaft, insert_records, lambda item: item[0])
                matches = [(handle, label) for (point, handle, label), _ in nearby
                           if self.PolygonContainPoint(poly=shaft, point=point)]
                return matches or [("None", "None")]

            def in_built_up_area(shaft):
                return any(
                    self.PolygonContainPolygon(poly1=area, poly2=shaft)
                    for area in index.areas_near(self.bbuadct, shaft)
                )

            def repetitions(shaft):
                nonlocal floor_area_count
                if not special or floor_area_count == 0:
                    yield 1
                    return
                if floor_area_count is not None:
                    if in_built_up_area(shaft):
                        yield from range(1, floor_area_count + 1)
                    return

                # Each area matching the floor contributes a full group of rows
                # if the shaft meets ANY built-up area. Count once per floor,
                # yielding in order so a later damaged record keeps earlier rows.
                floor_area_count = 0
                for area in index.areas_near(self.bbuadct, self.f_poly):
                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=area):
                        if floor_area_count == 0:
                            inside = in_built_up_area(shaft)
                        floor_area_count += 1
                        if inside:
                            yield floor_area_count
                if floor_area_count == 0:
                    yield 1

            shafts = index.near("fire_shafts", self.f_poly, self.fsdict.items, lambda item: item[1][1])
            for (shaft_id, value), _ in shafts:
                shaft = value[1]
                if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=shaft):
                    continue
                for copy_number in repetitions(shaft):
                    if copy_number == 1:
                        fittings = shaft_fittings(shaft)
                        area_text = str(round(shaft.area, 2))
                    for handle, label in fittings:
                        rows.append({
                            "BUILDING_ID": self.b_id,
                            "BUILDING_LABEL": self.b_name,
                            "FLOOR_ID": self.f_id,
                            "FLOOR_LABEL": self.f_name,
                            "FIRE_SHAFT_ID": shaft_id,
                            "FIRE_SHAFT_LABEL": value[0],
                            "FIRE_SHAFT_AREA": area_text,
                            "FIRE_FIGHTING_ID": handle,
                            "FIRE_FIGHTING_LABEL": label,
                        })
        except Exception:
            logging.error(traceback.print_exc())
        return rows

    def AUseContainsFloor(self):
        AccessoryUseList = []
        try:
            for AccessoryUse_id, AccessoryUseLabelPoly in self._ffi_index.records(self.ausedict, self.f_poly):

                AccessoryUseLabe = AccessoryUseLabelPoly[0].lower().replace(" ","")
                AccessoryUseName = AccessoryUseLabelPoly[0].replace("/", " ").replace("\n", " ")
                if "pump" in AccessoryUseLabe or "tank" in AccessoryUseLabe or "sump" in AccessoryUseLabe :

                    # if self.f_poly.contains(AccessoryUseLabelPoly[1]) == True or self.f_poly.touches( AccessoryUseLabelPoly[1]) == True or round(self.f_poly.distance(AccessoryUseLabelPoly[1]),1) == 0.0:
                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=AccessoryUseLabelPoly[1]):
                        AccessoryUsetDict = dict()

                        AccessoryUsetDict['BUILDING_ID'] = self.b_id

                        AccessoryUsetDict['BUILDING_LABEL'] = self.b_name

                        AccessoryUsetDict['FLOOR_ID'] = self.f_id

                        AccessoryUsetDict['FLOOR_LABEL'] = self.f_name

                        AccessoryUsetDict['ACCESSORYUSE_ID'] = AccessoryUse_id

                        AccessoryUsetDict['ACCESSORYUSE_LABEL'] =AccessoryUseName

                        AccessoryUsetDict['ACCESSORYUSE_AREA'] = str(AccessoryUseLabelPoly[2])

                        AccessoryUsetDict['FIRE_FIGHTING_ID'] = "None"

                        AccessoryUsetDict['FIRE_FIGHTING_LABEl'] = "None"

                        AccessoryUseList.append(AccessoryUsetDict)
        except Exception:
            logging.error(traceback.print_exc())
        return AccessoryUseList

    def Count_Pumps_With_OHT(self, *args):
        Final_List = []
        try:
            index, FloorPoly, FloorLabel, Building_id, BuildingLabelPoly, Floor_id = args[:6]
            if not isinstance(index, _FireFightingPumpIndex):
                index = _FireFightingPumpIndex(index)
            index.prepare()
            floor_membership = {}
            for oht_id, tank in index.on_floor(index.tanks, FloorPoly):
                oht_name, polygon_label_oht = tank[0], tank[1]
                if not self.PolygonContainPolygon(poly1=FloorPoly, poly2=polygon_label_oht):
                    continue
                for lpm_id, pump in index.near_container(polygon_label_oht):
                    lpm_name, polygon_label_lpm = pump[0], pump[1]
                    # Both the tank and pump must match this floor on the OHT path.
                    if lpm_id not in floor_membership:
                        floor_membership[lpm_id] = self.PolygonContainPolygon(
                            poly1=FloorPoly, poly2=polygon_label_lpm)
                    if not floor_membership[lpm_id]:
                        continue
                    if round(polygon_label_oht.distance(polygon_label_lpm), 2) <= 0.4:
                        FireFighting_Pumps = dict()
                        FireFighting_Pumps['BUILDING_ID'] = Building_id
                        FireFighting_Pumps['BUILDING_LABEL'] = BuildingLabelPoly
                        FireFighting_Pumps['FLOOR_ID'] = Floor_id
                        FireFighting_Pumps['FLOOR_LABEL'] = FloorLabel
                        FireFighting_Pumps['CONTAINER_ID'] = oht_id
                        FireFighting_Pumps['CONTAINER_LABEL'] = oht_name
                        FireFighting_Pumps['CONTAINER_AREA'] = str(round(polygon_label_oht.area,2))
                        FireFighting_Pumps['FIRE_FIGHTING_PUMP_ID'] = lpm_id
                        FireFighting_Pumps['FIRE_FIGHTING_PUMP'] = lpm_name

                        Final_List.append(FireFighting_Pumps)
        except Exception:
            logging.error(traceback.print_exc())
        return Final_List

    def FFContainsFloor(self):
        FireFightingList = []
        try:
            index = self.ffidict
            if not isinstance(index, _FireFightingPumpIndex):
                # Preserve standalone FBFloor callers that pass raw dictionaries.
                index = _FireFightingPumpIndex(index, self.ausedict)
            index.prepare()
            if not index.pumps[0]:
                return FireFightingList

            for AccessoryUse_id, AUseLabelPoly in index.on_floor(index.areas, self.f_poly):
                if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=AUseLabelPoly[1]):
                    continue
                # Here only the accessory area is floor-filtered. Its pump may be
                # just outside the floor, so query the drawing-wide pump index.
                for FireFighting_id, FFLabelPoly in index.near_container(AUseLabelPoly[1]):
                    if (self.PolygonContainPolygon(poly1=AUseLabelPoly[1], poly2=FFLabelPoly[1])
                            or round(AUseLabelPoly[1].distance(FFLabelPoly[1]), 2) <= 0.4):
                        FireFighting_Pumps = dict()
                        FireFighting_Pumps['BUILDING_ID'] = self.b_id
                        FireFighting_Pumps['BUILDING_LABEL'] = self.b_name
                        FireFighting_Pumps['FLOOR_ID'] = self.f_id
                        FireFighting_Pumps['FLOOR_LABEL'] = self.f_name
                        FireFighting_Pumps['CONTAINER_ID'] = AccessoryUse_id
                        FireFighting_Pumps['CONTAINER_LABEL'] = AUseLabelPoly[0]
                        FireFighting_Pumps['CONTAINER_AREA'] = str(round(AUseLabelPoly[1].area,2))
                        FireFighting_Pumps['FIRE_FIGHTING_PUMP_ID'] = FireFighting_id
                        FireFighting_Pumps['FIRE_FIGHTING_PUMP'] = FFLabelPoly[0]
                        FireFightingList.append(FireFighting_Pumps)

            FireFightingList.extend(self.Count_Pumps_With_OHT(
                index, self.f_poly, self.f_name, self.b_id, self.b_name, self.f_id))
        except Exception:
            logging.error(traceback.print_exc())
        return FireFightingList

    def FloorContains_Sprinkler(self,floor_poly):
        block_entity_list = []
        try:
            def pairs():
                for block in self.sprinkler:
                    yield Point([block.dxf.insert[0], block.dxf.insert[1]]), block

            for point, block in _SprinklerLayer.candidates(self._sprinkler_layers, "blocks", floor_poly, pairs):
                if self.PolygonContainPoint(poly=floor_poly, point=point):
                    block_entity_list.append(block)
        except Exception:
            logging.error(traceback.print_exc())
        return block_entity_list

    def sprinkler_in_container(self,sprinlers,container_poly):
        sprinklerPT_type="None"
        sprinklerPT_count=0
        sprinklerSW_type="None"
        sprinklerSW_count=0
        sprinklerUP_type="None"
        sprinklerUP_count=0
        sprinklerOTHER_type=set()
        sprinklerOTHER_count=0

        # Expand the floor's blocks only once, when the first container needs them.
        if self._sprinkler_labels is None or self._sprinkler_labels[0] is not sprinlers:
            reader = self._sprinkler_layers.setdefault("label_reader", _BlockTextReader())
            labels = _SprinklerLayer(_SprinklerLayer.labels(sprinlers, reader))
            self._sprinkler_labels = (sprinlers, labels)

        for sprinkler_point, sprinkler_label in self._sprinkler_labels[1].near(container_poly):
            if self.PolygonContainPoint(poly=container_poly, point=sprinkler_point):
                # Inside and outside a BUA the label classification is identical.
                filter_block_label = sprinkler_label.lower().replace(" ", "")
                if "pt" in filter_block_label:
                    sprinklerPT_type = "PT"
                    sprinklerPT_count += 1
                elif "sw" in filter_block_label:
                    sprinklerSW_type = "SW"
                    sprinklerSW_count += 1
                elif "up" in filter_block_label:
                    sprinklerUP_type = "UP"
                    sprinklerUP_count += 1
                else:
                    sprinklerOTHER_type.add(sprinkler_label)
                    sprinklerOTHER_count += 1

        return (sprinklerPT_type, sprinklerPT_count, sprinklerSW_type, sprinklerSW_count,sprinklerUP_type,
                sprinklerUP_count,sprinklerOTHER_type,sprinklerOTHER_count)

    def BasementFContains_Sprinkler(self,*args):
        roomListData = []
        try:
            containers_data = args[0]
            parking_data=args[1]
            spblock_pts=args[2]
            floor_poly=args[3]
            for park_value in parking_data:
                # carpet_area_name = "None"

                if self.PolygonContainPolygon(poly1=floor_poly, poly2=park_value[3]):

                    blockbua_inside_park = False

                    for blockbua_id, blockbua_value in self._sprinkler_areas(self.bbuadct, park_value[3]):

                        if self.PolygonContainPolygon(poly1=park_value[3], poly2=blockbua_value[2]):

                            btot_sprinklerPT_count = 0
                            btot_sprinklerSW_count = 0
                            btot_sprinklerUP_count = 0
                            btot_sprinklerOTHER_count = 0

                            bcontainer_sp = self.sprinkler_in_container(spblock_pts, blockbua_value[2])

                            blksprinklerPT_type = bcontainer_sp[0]
                            blksprinklerPT_count = bcontainer_sp[1]
                            blksprinklerSW_type = bcontainer_sp[2]
                            blksprinklerSW_count = bcontainer_sp[3]
                            blksprinklerUP_type = bcontainer_sp[4]
                            blksprinklerUP_count = bcontainer_sp[5]
                            blksprinklerOTHER_type = bcontainer_sp[6]
                            blksprinklerOTHER_count = bcontainer_sp[7]

                            if blksprinklerPT_count > 0 or blksprinklerSW_count > 0 or blksprinklerUP_count > 0 or blksprinklerOTHER_count > 0:
                                blksprinklerOTHER_label = ",".join(
                                    blksprinklerOTHER_type) if blksprinklerOTHER_type else "null"
                                blkcontainer_area = round(blockbua_value[2].area, 2)
                                # print(blkcontainer_area)
                                blkcontaner_id = blockbua_value[0]
                                blkcontainer_label = blockbua_value[1].replace("\n", " ")
                                vshaft_void_area = self.tot_area_voidVshaftliftstairaccess(blockbua_value[2])

                                SprinklerDict = {
                                    "carpet_area_name": "None",
                                    "container_id": blkcontaner_id,
                                    "container_label": blkcontainer_label,
                                    "container_area": round(blkcontainer_area -  vshaft_void_area,2),
                                    "pt_count": abs(blksprinklerPT_count - btot_sprinklerPT_count),
                                    "pt_label": blksprinklerPT_type,
                                    "sw_count": abs(blksprinklerSW_count - btot_sprinklerSW_count),
                                    "sw_label": blksprinklerSW_type,
                                    "up_count": abs(blksprinklerUP_count - btot_sprinklerUP_count),
                                    "up_label": blksprinklerUP_type,
                                    "other_count": abs(blksprinklerOTHER_count - btot_sprinklerOTHER_count),
                                    "other_label": blksprinklerOTHER_label
                                }
                                # print(SprinklerDict)
                                roomListData.append(SprinklerDict)

                            blockbua_inside_park = True

                    if not blockbua_inside_park:
                        Ptot_sprinklerPT_count = 0
                        Ptot_sprinklerSW_count = 0
                        Ptot_sprinklerUP_count = 0
                        Ptot_sprinklerOTHER_count = 0


                        pcontainer_sp = self.sprinkler_in_container(spblock_pts, park_value[3])

                        parksprinklerPT_type = pcontainer_sp[0]
                        parksprinklerPT_count = pcontainer_sp[1]
                        parksprinklerSW_type = pcontainer_sp[2]
                        parksprinklerSW_count = pcontainer_sp[3]
                        parksprinklerUP_type = pcontainer_sp[4]
                        parksprinklerUP_count = pcontainer_sp[5]
                        parksprinklerOTHER_type = pcontainer_sp[6]
                        parksprinklerOTHER_count = pcontainer_sp[7]

                        if parksprinklerPT_count > 0 or parksprinklerSW_count > 0 or parksprinklerUP_count > 0 or parksprinklerOTHER_count > 0:
                            parksprinklerOTHER_label = ",".join(parksprinklerOTHER_type) if parksprinklerOTHER_type else "null"
                            parkcontainer_area = round(park_value[3].area, 2)

                            parkcontaner_id = park_value[0]
                            parkcontainer_label = park_value[2].replace("\n", " ")
                            vshaft_void_area = self.tot_area_voidVshaftliftstairaccess(park_value[3])

                            SprinklerDict = {
                                "carpet_area_name": "None",
                                "container_id": parkcontaner_id,
                                "container_label": parkcontainer_label,
                                "container_area": round(parkcontainer_area -  vshaft_void_area,2),
                                "pt_count": abs(parksprinklerPT_count - Ptot_sprinklerPT_count),
                                "pt_label": parksprinklerPT_type,
                                "sw_count": abs(parksprinklerSW_count - Ptot_sprinklerSW_count),
                                "sw_label": parksprinklerSW_type,
                                "up_count": abs(parksprinklerUP_count - Ptot_sprinklerUP_count),
                                "up_label": parksprinklerUP_type,
                                "other_count": abs(parksprinklerOTHER_count - Ptot_sprinklerOTHER_count),
                                "other_label": parksprinklerOTHER_label
                            }

                            roomListData.append(SprinklerDict)

            for Containvalue in containers_data:
                Ptot_sprinklerPT_count = 0
                Ptot_sprinklerSW_count = 0
                Ptot_sprinklerUP_count = 0
                Ptot_sprinklerOTHER_count = 0

                pcontainer_sp = self.sprinkler_in_container(spblock_pts, Containvalue[3])

                parksprinklerPT_type = pcontainer_sp[0]
                parksprinklerPT_count = pcontainer_sp[1]
                parksprinklerSW_type = pcontainer_sp[2]
                parksprinklerSW_count = pcontainer_sp[3]
                parksprinklerUP_type = pcontainer_sp[4]
                parksprinklerUP_count = pcontainer_sp[5]
                parksprinklerOTHER_type = pcontainer_sp[6]
                parksprinklerOTHER_count = pcontainer_sp[7]

                if parksprinklerPT_count > 0 or parksprinklerSW_count > 0 or parksprinklerUP_count > 0 or parksprinklerOTHER_count > 0:
                    parksprinklerOTHER_label = ",".join(parksprinklerOTHER_type) if parksprinklerOTHER_type else "null"
                    container_area = round(Containvalue[3].area, 2)

                    parkcontaner_id = Containvalue[0]
                    parkcontainer_label = Containvalue[2].replace("\n", " ")
                    vshaft_void_area = self.tot_area_voidVshaftliftstairaccess(Containvalue[3])

                    SprinklerDict = {
                        "carpet_area_name": "None",
                        "container_id": parkcontaner_id,
                        "container_label": parkcontainer_label,
                        "container_area": round(container_area - vshaft_void_area, 2),
                        "pt_count": abs(parksprinklerPT_count - Ptot_sprinklerPT_count),
                        "pt_label": parksprinklerPT_type,
                        "sw_count": abs(parksprinklerSW_count - Ptot_sprinklerSW_count),
                        "sw_label": parksprinklerSW_type,
                        "up_count": abs(parksprinklerUP_count - Ptot_sprinklerUP_count),
                        "up_label": parksprinklerUP_type,
                        "other_count": abs(parksprinklerOTHER_count - Ptot_sprinklerOTHER_count),
                        "other_label": parksprinklerOTHER_label
                    }

                    roomListData.append(SprinklerDict)

        except:
            print(traceback.print_exc())
        return roomListData

    def NormalFContains_Sprinkler(self,*args):

        list_container=[]
        try:

            containers_data = args[0]
            spblock_pts = args[1]
            floor_poly = args[2]

            for containerdata in containers_data:

                if self.PolygonContainPolygon(poly1=floor_poly, poly2=containerdata[3]):


                    containre_sp = self.sprinkler_in_container(spblock_pts, containerdata[3])

                    sprinklerPT_type = containre_sp[0]
                    sprinklerPT_count = containre_sp[1]
                    sprinklerSW_type = containre_sp[2]
                    sprinklerSW_count = containre_sp[3]
                    sprinklerUP_type = containre_sp[4]
                    sprinklerUP_count = containre_sp[5]
                    sprinklerOTHER_type = containre_sp[6]
                    sprinklerOTHER_count = containre_sp[7]

                    if sprinklerPT_count > 0 or sprinklerSW_count > 0 or sprinklerUP_count > 0 or sprinklerOTHER_count > 0:
                        sprinklerOTHER_label = ",".join(
                            sprinklerOTHER_type) if sprinklerOTHER_type else "null"
                        container_area = round(containerdata[3].area, 2)

                        container_id = containerdata[1].dxf.handle
                        container_label = containerdata[2].replace("\n", " ")
                        vshaft_void_area = self.tot_area_voidVshaftliftstairaccess(containerdata[3])

                        SprinklerDict = {
                            "carpet_area_name": "None",
                            "container_id": container_id,
                            "container_label": container_label,
                            "container_area": round(container_area - vshaft_void_area,2),
                            "pt_count": sprinklerPT_count,
                            "pt_label": sprinklerPT_type,
                            "sw_count": sprinklerSW_count,
                            "sw_label": sprinklerSW_type,
                            "up_count": sprinklerUP_count,
                            "up_label": sprinklerUP_type,
                            "other_count": sprinklerOTHER_count,
                            "other_label": sprinklerOTHER_label
                        }

                        list_container.append(SprinklerDict)

        except:
            logging.error(traceback.print_exc())
        return list_container

    def SprinklerData(self,*args):

        All_SprinklerData = []
        try:
            PTRoomDataSprinkler = args[0]

            for dis_entity in PTRoomDataSprinkler:

                pdict = dict()

                pdict['BUILDING_ID'] = self.b_id

                pdict['BUILDING_NAME'] = self.b_name

                pdict['FLOOR_ID'] = self.f_id

                pdict['FLOOR_NAME'] = self.f_name

                pdict['CARPETAREA_NAME'] = dis_entity.get("carpet_area_name",None)

                pdict['CONTAINER_ID'] = dis_entity.get("container_id",None)

                pdict['CONTAINER_NAME'] = dis_entity.get("container_label",None)

                pdict['CONTAINER_AREA'] = str(dis_entity.get("container_area",0.0))

                pdict['PT_COUNT']=str(dis_entity.get("pt_count",0))

                pdict['PT_LABEL']=dis_entity.get("pt_label",None)

                pdict['SW_COUNT']=str(dis_entity.get("sw_count",0))

                pdict['SW_LABEL']=dis_entity.get("sw_label",None)

                pdict['UP_COUNT']=str(dis_entity.get("up_count",0))

                pdict['UP_LABEL']=dis_entity.get("up_label",None)

                pdict['OTHER_COUNT']=str(dis_entity.get("other_count",0))

                pdict['OTHER_LABEL']=dis_entity.get("other_label",None)

                All_SprinklerData.append(pdict)
        except Exception:
            logging.error(traceback.print_exc())
        return All_SprinklerData

    """
    def FireDoor_TD_End_Point(self, polyline_points):

        end_point = Point(polyline_points.coords[-1])

        min_distance = float("inf")

        for fdid, fdpoly in self.fddict.items():


            fd_polygon = fdpoly[1]

            if not self.PolygonContainPolygon(
                    poly1=self.f_poly,
                    poly2=fd_polygon
            ):
                continue

            # # Endpoint is on fire door
            # if fd_polygon.contains(polyline_points) or fd_polygon.touches(polyline_points) or round(fd_polygon.distance(polyline_points),2)==0.0 :
            #     return 0.0

            distance = round(end_point.distance(fd_polygon),2)

            min_distance = min(min_distance, distance)

        return None if min_distance == float("inf") else min_distance

    def Room_TD_Start_Point(self,polyline_points):
        start_point = Point(polyline_points.coords[0])

        for roomid, roompoly in self.RoomDict.items():

            room_polygon = roompoly[1]

            if not self.PolygonContainPolygon(poly1=self.f_poly,poly2=room_polygon):
                continue

            room_lines = []

            # Convert virtual entities to shapely lines
            for vir_ent in roompoly[2].virtual_entities():
                if vir_ent.dxftype() == "LINE":
                    p1 = (vir_ent.dxf.start.x,vir_ent.dxf.start.y)
                    p2 = (vir_ent.dxf.end.x,vir_ent.dxf.end.y)
                    room_lines.append(LineString([p1, p2]))

            intersection_points = []
            for i in range(len(room_lines)):
                for j in range(i + 1, len(room_lines)):
                    line1 = room_lines[i]
                    line2 = room_lines[j]
                    inter = line1.intersection(line2)
                    if inter.is_empty:
                        continue
                    # print(f"Line {i} intersects Line {j}: {inter.geom_type}")
                    if inter.geom_type == "Point":
                        intersection_points.append(Point(inter.x, inter.y))
                    elif inter.geom_type == "MultiPoint":
                        intersection_points.extend( [Point(p.x, p.y) for p in inter.geoms])



            min_distance = float("inf")

            if room_polygon.contains(start_point):
                for pt in intersection_points:


                    distance = round(start_point.distance(pt),2)
                    if distance < min_distance:
                        min_distance = distance
                if min_distance:
                    return  min_distance
    """

    def staircase_and_fire_door(self):
        return (
                [fdpoly[1] for fdpoly in self.fddict.values()] +
                [st_poly[1] for st_poly in self.stdict.values()]
        )


    def FireDoor_TD_End_Point(self, polyline_points, floor_exits=None):
        start_point = Point(polyline_points.coords[0])
        end_point = Point(polyline_points.coords[-1])
        min_distance = float("inf")

        if floor_exits is None:
            floor_exits = (poly for poly in self.staircase_and_fire_door()
                           if self.PolygonContainPolygon(poly1=self.f_poly, poly2=poly))
        for fd_polygon in floor_exits:
            # Check both start and end points
            for travel_point in [start_point, end_point]:
                # # If point is inside or touches fire door
                # if (fd_polygon.contains(travel_point) or fd_polygon.touches(travel_point)or round(fd_polygon.distance(travel_point), 2) == 0.0):
                #     return 0.0
                distance = round(travel_point.distance(fd_polygon),2)
                if distance < min_distance:
                    min_distance = distance

        return None if min_distance == float("inf") else min_distance


    # Updated on 07-10-2026
    """
    def Room_TD_Start_Point(self, polyline_points):
        start_point = Point(polyline_points.coords[0])
        end_point = Point(polyline_points.coords[-1])
        for roomid, roompoly in self.RoomDict.items():
            room_polygon = roompoly[1]
            if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=room_polygon):
                continue
            room_lines = []
            # Convert virtual entities to shapely lines
            for vir_ent in roompoly[2].virtual_entities():
                if vir_ent.dxftype() == "LINE":
                    p1 = (vir_ent.dxf.start.x, vir_ent.dxf.start.y)
                    p2 = ( vir_ent.dxf.end.x,vir_ent.dxf.end.y)
                    room_lines.append(LineString([p1, p2]))
            intersection_points = []

            # Find all intersection points between room lines
            for i in range(len(room_lines)):
                for j in range(i + 1, len(room_lines)):
                    line1 = room_lines[i]
                    line2 = room_lines[j]
                    inter = line1.intersection(line2)
                    if inter.is_empty:
                        continue
                    if inter.geom_type == "Point":
                        intersection_points.append(Point(inter.x, inter.y))
                    elif inter.geom_type == "MultiPoint":
                        intersection_points.extend([ Point(p.x, p.y) for p in inter.geoms])

            min_distance = float("inf")
            # Check both start and end points
            for travel_point in [start_point, end_point]:
                if room_polygon.contains(travel_point):
                    for pt in intersection_points:
                        distance = round(travel_point.distance(pt),2)
                        if distance < min_distance:
                            min_distance = distance

            if min_distance != float("inf"):
                return min_distance

        return None
    """

    @staticmethod
    def _td_room_corners(roompoly):
        room_lines = []
        # Convert virtual entities to shapely lines
        for vir_ent in roompoly[2].virtual_entities():
            if vir_ent.dxftype() == "LINE":
                p1 = (vir_ent.dxf.start.x, vir_ent.dxf.start.y)
                p2 = (vir_ent.dxf.end.x, vir_ent.dxf.end.y)
                room_lines.append(LineString([p1, p2]))
        intersection_points = []

        # Find all intersection points between room lines
        for i in range(len(room_lines)):
            for j in range(i + 1, len(room_lines)):
                line1 = room_lines[i]
                line2 = room_lines[j]
                inter = line1.intersection(line2)
                if inter.is_empty:
                    continue
                if inter.geom_type == "Point":
                    intersection_points.append(Point(inter.x, inter.y))
                elif inter.geom_type == "MultiPoint":
                    intersection_points.extend([Point(p.x, p.y) for p in inter.geoms])
        return intersection_points

    def Room_TD_Start_Point(self, polyline_points, floor_rooms=None, corners=None):
        start_point = Point(polyline_points.coords[0])
        end_point = Point(polyline_points.coords[-1])
        if floor_rooms is None:
            floor_rooms = [key for key, value in self.RoomDict.items()
                           if self.PolygonContainPolygon(poly1=self.f_poly, poly2=value[1])]
        if corners is None:
            corners = {}

        # Preserve the two-room threshold and the first qualifying room in DXF order.
        matching_rooms_count = 0
        for roomid in floor_rooms:
            if self.RoomDict[roomid][1].intersects(polyline_points):
                matching_rooms_count += 1
                if matching_rooms_count == 2:
                    break
        if matching_rooms_count < 2:
            return 0.0

        for roomid in floor_rooms:
            roompoly = self.RoomDict[roomid]
            room_polygon = roompoly[1]
            min_distance = float("inf")
            for travel_point in (start_point, end_point):
                if room_polygon.intersects(travel_point) or room_polygon.contains(travel_point):
                    if roomid not in corners:
                        corners[roomid] = self._td_room_corners(roompoly)
                    for pt in corners[roomid]:
                        distance = round(travel_point.distance(pt), 2)

                        if distance < min_distance:
                            min_distance = distance

            if min_distance != float("inf"):
                return min_distance

        return 0.0

    def Room_and_Door_Points(self, index=None):
        if index is None:
            index = _TravelDistanceIndex(())
            index.prepare(self)
        room_doors = {}
        for room_polygon, roomid in index.rooms.near(self.f_poly):
            if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=room_polygon):
                continue
            doors = []
            # Search relative to the room, even for doors outside the floor outline.
            for group in (index.doors, index.fire_doors):
                for door_polygon, _ in group.near(room_polygon, padding=0.21):
                    if room_polygon.intersects(door_polygon) or room_polygon.touches(door_polygon) or round(
                            room_polygon.distance(door_polygon), 2) <= 0.2:
                        doors.append(door_polygon)
            room_doors[roomid] = {"room_poly": room_polygon, "doors": doors}
        return room_doors


    def td_touches_door(self, room_doors, travel_line):

        if not room_doors:
            return "No"  # or return dict() / whatever your td_cross variable expects

        for roomid, room_data in room_doors.items():

            room_poly = room_data["room_poly"]
            doors = room_data["doors"]

            crossings = travel_line.intersection(room_poly.boundary)

            if crossings.is_empty:
                continue

            if crossings.geom_type == "Point":
                crossing_points = [crossings]

            elif crossings.geom_type == "MultiPoint":
                crossing_points = list(crossings.geoms)

            elif hasattr(crossings, "geoms"):
                crossing_points = []

                for points_geom in crossings.geoms:

                    if points_geom.geom_type == "Point":
                        crossing_points.append(points_geom)

                    elif points_geom.geom_type == "MultiPoint":
                        crossing_points.extend(list(points_geom.geoms))
            else:
                continue

            # Check every crossing point
            for Room_and_Door_pt in crossing_points:

                passed_through_door = False

                for door_poly in doors:

                    if door_poly.buffer(0.001).intersects(Room_and_Door_pt):
                        passed_through_door = True
                        break

                if not passed_through_door:
                    # print(f"Room {roomid}: Crossing Point {Room_and_Door_pt.x:.3f}, {Room_and_Door_pt.y:.3f} is not on a door")
                    return "No"

        return "Yes"
    def is_ignore_td(self, label_touchwith_line):

        if not label_touchwith_line:
            return False

        label_text = str(label_touchwith_line[0]).lower().replace(" ", "")

        return ("dead" in label_text or "corridor" in label_text)

    def TDistanceData(self):
        Travel_Distance_List = []
        try:
            index = self.t_distance
            if not isinstance(index, _TravelDistanceIndex):
                # Also support callers constructing a single FBFloor with raw DXF entities.
                index = _TravelDistanceIndex(index)
            index.prepare(self)
            fname = self.f_name.lower().replace(" ", "")
            check_bua = any(fn in fname for fn in ("basement", "cellar", "basements", "podium"))
            room_doors = None
            corners = {}
            bua_count = 0

            for polyline_points, polyline_id in index.routes.near(self.f_poly):
                if not self.PolygonContainLine(poly=self.f_poly, line=polyline_points):
                    continue

                if room_doors is None:
                    # Build these once for this floor, only if it has a matching route.
                    room_doors = self.Room_and_Door_Points(index)
                    floor_exits = [
                        polygon for group in (index.fire_doors, index.stairs)
                        for polygon, _ in group.near(self.f_poly)
                        if self.PolygonContainPolygon(poly1=self.f_poly, poly2=polygon)
                    ]
                    if check_bua:
                        bua_count = sum(1 for value in self.bbuadct.values()
                                        if self.PolygonContainPolygon(poly1=self.f_poly, poly2=value[2]))

                # Keep the existing drawing-wide BUA test and one row per matching floor
                # zone. A floor with no matching BUA uses the normal single-row path.
                if bua_count and not self.bua_contain_data(polyline_points, "line"):
                    continue
                label_touchwith_line = index.matching_labels(polyline_points)
                if self.is_ignore_td(label_touchwith_line):
                    continue
                # Restrict both checks to floor rooms near this route, in drawing order.
                route_rooms = {key: room_doors[key] for _, key in index.rooms.near(polyline_points)
                               if key in room_doors}
                # td_touches_door distinguishes an empty floor from a route clear of every room.
                td_cross = self.td_touches_door(route_rooms or room_doors, polyline_points)
                start_dis = self.Room_TD_Start_Point(polyline_points, route_rooms, corners)
                end_dis = self.FireDoor_TD_End_Point(polyline_points, floor_exits)
                polyline_length = round(polyline_points.length, 2)

                for _ in range(bua_count or 1):
                    Travel_Distance_Dict = dict()
                    Travel_Distance_Dict['BUILDING_ID'] = self.b_id
                    Travel_Distance_Dict['BUILDING_NAME'] = self.b_name
                    Travel_Distance_Dict['FLOOR_ID'] = self.f_id
                    Travel_Distance_Dict['FLOOR_NAME'] = self.f_name
                    Travel_Distance_Dict['TD_ID'] = polyline_id
                    Travel_Distance_Dict['TD_LENGTH'] = str(polyline_length)
                    Travel_Distance_Dict['TD_NAME'] = label_touchwith_line[0] if len(label_touchwith_line) > 0 else "None"
                    Travel_Distance_Dict['TD_CROSSING_THROUGH_DOOR'] = td_cross
                    Travel_Distance_Dict['TD_FARTHEST_DISTANCE'] = "0.0" if (start_dis is None or str(start_dis) in ["None", "inf","-inf"])  else str(start_dis)
                    Travel_Distance_Dict['TD_ENDING_DISTANCE'] = "0.0" if (end_dis is None or str(end_dis) in ["None", "inf", "-inf"]) else str(end_dis)
                    Travel_Distance_List.append(Travel_Distance_Dict)

            if index.route_error is not None:
                error_type, args = index.route_error
                raise error_type(*args)
        except Exception:
            logging.error(traceback.print_exc())
        return Travel_Distance_List

    def FFIData(self):
        FireFittingData = []
        try:
            index = getattr(self, "_ffi_index", None) or _FFIDataIndex()
            candidates = list(index.on_floor(self.ffi, self.f_poly))
            fname = self.f_name.lower().replace(" ", "")
            special = any(fn in fname for fn in ("basement", "cellar", "basements", "podium"))
            floor_area_count = None

            def in_any_area(point):
                return any(
                    self.PolygonContainPoint(poly=area, point=point)
                    for area in index.areas_near(self.bbuadct, point)
                )

            def repetitions(point):
                nonlocal floor_area_count
                if not special or floor_area_count == 0:
                    yield 1
                    return
                if floor_area_count is not None:
                    if in_any_area(point):
                        yield from range(1, floor_area_count + 1)
                    return

                # Count matching floor areas once. Yield as we go to keep rows
                # preceding a damaged area. Point membership uses ALL areas.
                count = 0
                for area in index.areas_near(self.bbuadct, self.f_poly):
                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=area):
                        if count == 0:
                            inside = in_any_area(point)
                        count += 1
                        if inside:
                            yield count
                floor_area_count = count
                if not count:
                    yield 1

            def add_row(handle, name, label):
                FireFittingData.append({
                    'BUILDING_ID': self.b_id,
                    'BUILDING_NAME': self.b_name,
                    'FLOOR_ID': self.f_id,
                    'FLOOR_NAME': self.f_name,
                    'FIRE_FIGHTING_ID': handle,
                    'FIRE_FIGHTING_NAME': str(name),
                    'FIRE_FIGHTING_LABEL': str(label),
                })

            # Standalone text precedes all block rows. Pump labels are emitted
            # once, independently of the built-up area filter.
            for entity, point in candidates:
                kind = entity.dxftype()
                if kind not in ("TEXT", "MTEXT"):
                    continue
                text = entity.dxf.text if kind == "TEXT" else entity.plain_text()
                if not text:
                    continue
                handle = entity.dxf.handle
                if point is None:
                    point = index.insertion(entity)
                if not self.PolygonContainPoint(poly=self.f_poly, point=point):
                    continue

                smoke_text = text.replace('-', '').replace("^J", "").replace("\n", " ")
                fire_text = smoke_text.lower().replace(" ", "")
                excluded = any(word in fire_text for word in ("pump", "firetankoht", "sump", "firesump", "lpm", "domestic"))
                for _ in repetitions(point):
                    if not excluded:
                        add_row(handle, smoke_text, smoke_text)

                if any(word in fire_text for word in ("lpm", "firetankoht", "domestic", "sump")):
                    label = None
                    if "electricalpump" in fire_text:
                        label = "MS"
                    if "jockeypump" in fire_text or "jockerypump" in fire_text:
                        label = "JS"
                    elif "boosterpump" in fire_text:
                        label = "BP"
                    elif "dieselpump" in fire_text:
                        label = "DP"
                    elif "watercurtain" in fire_text:
                        label = "WC"
                    elif "firetank" in fire_text:
                        label = "OHT"
                    elif "sump" in fire_text:
                        label = "SUMP"
                    elif "domestic" in fire_text:
                        label = "OHT"
                    if label is not None:
                        add_row(handle, label, smoke_text.replace(".00", "").replace(".0", ""))

            def read_block(entity):
                block_name = entity.dxf.name.replace(' ', '')
                handle = entity.dxf.handle
                # Keep every label, including blank ones that trigger the block-name fallback.
                texts = index.installation_texts.get(id(entity))
                if texts is None:
                    texts = []
                    for child in entity.virtual_entities():
                        kind = child.dxftype()
                        if kind in ("TEXT", "MTEXT"):
                            texts.append(child.dxf.text if kind == "TEXT" else child.plain_text())
                has_empty_text = any(not text.strip() for text in texts)
                block_label = None
                if not texts or has_empty_text:
                    block_label = self.FFI_Label_Block_Name(block_name)
                return handle, block_label, texts

            # Expand each selected block once. Keep only its labels for the
            # final pass so all block-name rows still appear before text rows.
            block_labels = {}
            for position, (entity, point) in enumerate(candidates):
                if entity.dxftype() != "INSERT":
                    continue
                if point is None:
                    point = index.insertion(entity)
                if not self.PolygonContainPoint(poly=self.f_poly, point=point):
                    continue
                copies = 0
                for copies in repetitions(point):
                    if copies == 1:
                        handle, block_label, texts = read_block(entity)
                    if block_label is not None:
                        add_row(handle, block_label[0], block_label[0])
                if copies and texts:
                    block_labels[position] = (handle, copies, texts)

            for position, (entity, point) in enumerate(candidates):
                if point is None and entity.dxftype() in ("TEXT", "MTEXT"):
                    # The final scan reads even blank text coordinates on bad DXFs.
                    index.insertion(entity)
                if position not in block_labels:
                    continue
                handle, copies, texts = block_labels[position]
                for _ in range(copies):
                    for text in texts:
                        if text != '':
                            smoke_text = text.replace('\n', ' ').replace("^J", "").replace("-", "")
                            label = self.FFInstallaionLabel(smoke_text)
                            if label:
                                add_row(handle, smoke_text, label)

        except Exception:
            logging.error(traceback.print_exc())

        return FireFittingData

    def HeaderPipeData(self):
        headerpipe_Data = []
        try:
            fname = self.f_name.lower().replace(" ", "")
            if any(fn in fname for fn in ("basement", "cellar", "basements","podium")):
                for headerpipe_entity, pipe_shape in self._ffi_index.pipes(self.hpipe, self.f_poly, header=True):
                    if headerpipe_entity.dxftype() == 'LWPOLYLINE':

                        if headerpipe_entity.closed == False:

                            header_poly_points = pipe_shape

                            if self.PolygonContainLine(poly=self.f_poly,line=header_poly_points):
                                blockbua_inside_Floor = False

                                for blockbua_id, blockbua_value in self._ffi_index.records(self.bbuadct, self.f_poly, column=2):

                                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=blockbua_value[2]):

                                        check_in_bua_zone=self.bua_contain_data(header_poly_points,"line")

                                        if check_in_bua_zone:

                                            hpseg_id = headerpipe_entity.dxf.handle

                                            hpseg_diameter = headerpipe_entity.dxf.lineweight * 0.01

                                            hpseg_width = self.inches_to_melimeter(hpseg_diameter)
                                            if hpseg_width is not None:
                                                hpdict = dict()

                                                hpdict['BUILDING_ID'] = self.b_id

                                                hpdict['BUILDING_NAME'] = self.b_name

                                                hpdict['FLOOR_ID'] = self.f_id

                                                hpdict['FLOOR_NAME'] = self.f_name

                                                hpdict['HEADER_PIPE_ID'] = hpseg_id

                                                hpdict['HEADER_PIPE_THICKNESS'] = str(hpseg_diameter)

                                                hpdict['HEADER_PIPE_WIDTH'] = str(0.0 if hpseg_width is None else hpseg_width)

                                                headerpipe_Data.append(hpdict)

                                        blockbua_inside_Floor = True

                                if not blockbua_inside_Floor:

                                    hpseg_id = headerpipe_entity.dxf.handle

                                    hpseg_diameter = headerpipe_entity.dxf.lineweight * 0.01

                                    hpseg_width = self.inches_to_melimeter(hpseg_diameter)
                                    if hpseg_width is not None:
                                        hpdict = dict()

                                        hpdict['BUILDING_ID'] = self.b_id

                                        hpdict['BUILDING_NAME'] = self.b_name

                                        hpdict['FLOOR_ID'] = self.f_id

                                        hpdict['FLOOR_NAME'] = self.f_name

                                        hpdict['HEADER_PIPE_ID'] = hpseg_id

                                        hpdict['HEADER_PIPE_THICKNESS'] = str(hpseg_diameter)

                                        hpdict['HEADER_PIPE_WIDTH'] = str(0.0 if hpseg_width is None else hpseg_width)

                                        headerpipe_Data.append(hpdict)
                    elif headerpipe_entity.dxftype() == 'LINE':

                            header_line_points = pipe_shape

                            if self.PolygonContainLine(poly=self.f_poly,line=header_line_points):
                                blockbua_inside_Floor = False

                                for blockbua_id, blockbua_value in self._ffi_index.records(self.bbuadct, self.f_poly, column=2):

                                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=blockbua_value[2]):

                                        check_in_bua_zone=self.bua_contain_data(header_line_points,"line")

                                        if check_in_bua_zone:

                                            hpseg_id = headerpipe_entity.dxf.handle

                                            hpseg_diameter = headerpipe_entity.dxf.lineweight * 0.01

                                            hpseg_width = self.inches_to_melimeter(hpseg_diameter)
                                            if hpseg_width is not None:
                                                hpdict = dict()

                                                hpdict['BUILDING_ID'] = self.b_id

                                                hpdict['BUILDING_NAME'] = self.b_name

                                                hpdict['FLOOR_ID'] = self.f_id

                                                hpdict['FLOOR_NAME'] = self.f_name

                                                hpdict['HEADER_PIPE_ID'] = hpseg_id

                                                hpdict['HEADER_PIPE_THICKNESS'] = str(hpseg_diameter)

                                                hpdict['HEADER_PIPE_WIDTH'] = str(0.0 if hpseg_width is None else hpseg_width)

                                                headerpipe_Data.append(hpdict)

                                        blockbua_inside_Floor = True

                                if not blockbua_inside_Floor:

                                    hpseg_id = headerpipe_entity.dxf.handle

                                    hpseg_diameter = headerpipe_entity.dxf.lineweight * 0.01

                                    hpseg_width = self.inches_to_melimeter(hpseg_diameter)
                                    if hpseg_width is not None:
                                        hpdict = dict()

                                        hpdict['BUILDING_ID'] = self.b_id

                                        hpdict['BUILDING_NAME'] = self.b_name

                                        hpdict['FLOOR_ID'] = self.f_id

                                        hpdict['FLOOR_NAME'] = self.f_name

                                        hpdict['HEADER_PIPE_ID'] = hpseg_id

                                        hpdict['HEADER_PIPE_THICKNESS'] = str(hpseg_diameter)

                                        hpdict['HEADER_PIPE_WIDTH'] = str(0.0 if hpseg_width is None else hpseg_width)

                                        headerpipe_Data.append(hpdict)
            else:
                for headerpipe_entity, pipe_shape in self._ffi_index.pipes(self.hpipe, self.f_poly, header=True):
                    if headerpipe_entity.dxftype() == 'LWPOLYLINE':

                        if headerpipe_entity.closed == False:

                            header_poly_points = pipe_shape

                            if self.PolygonContainLine(poly=self.f_poly, line=header_poly_points):

                                hpseg_id = headerpipe_entity.dxf.handle

                                hpseg_diameter = headerpipe_entity.dxf.lineweight * 0.01

                                hpseg_width = self.inches_to_melimeter(hpseg_diameter)
                                if hpseg_width is not None:
                                    hpdict = dict()

                                    hpdict['BUILDING_ID'] = self.b_id

                                    hpdict['BUILDING_NAME'] = self.b_name

                                    hpdict['FLOOR_ID'] = self.f_id

                                    hpdict['FLOOR_NAME'] = self.f_name

                                    hpdict['HEADER_PIPE_ID'] = hpseg_id

                                    hpdict['HEADER_PIPE_THICKNESS'] = str(hpseg_diameter)

                                    hpdict['HEADER_PIPE_WIDTH'] = str(0.0 if hpseg_width is None else hpseg_width)

                                    headerpipe_Data.append(hpdict)
                    elif headerpipe_entity.dxftype() == 'LINE':

                            header_line_points = pipe_shape

                            if self.PolygonContainLine(poly=self.f_poly,line=header_line_points):

                                hpseg_id = headerpipe_entity.dxf.handle

                                hpseg_diameter = headerpipe_entity.dxf.lineweight * 0.01

                                hpseg_width = self.inches_to_melimeter(hpseg_diameter)
                                if hpseg_width is not None:
                                    hpdict = dict()

                                    hpdict['BUILDING_ID'] = self.b_id

                                    hpdict['BUILDING_NAME'] = self.b_name

                                    hpdict['FLOOR_ID'] = self.f_id

                                    hpdict['FLOOR_NAME'] = self.f_name

                                    hpdict['HEADER_PIPE_ID'] = hpseg_id

                                    hpdict['HEADER_PIPE_THICKNESS'] = str(hpseg_diameter)

                                    hpdict['HEADER_PIPE_WIDTH'] = str(0.0 if hpseg_width is None else hpseg_width)

                                    headerpipe_Data.append(hpdict)





        except Exception:
            logging.error(traceback.print_exc())
        return headerpipe_Data

    def FirePipe(self):
        firepipe_Data = []
        try:
            fname = self.f_name.lower().replace(" ", "")
            if any(fn in fname for fn in ("basement", "cellar", "basements","podium")):
                for firepipe_entity, pipe_shape in self._ffi_index.pipes(self.fp_entities, self.f_poly):
                    if firepipe_entity.dxftype() == 'LWPOLYLINE' and firepipe_entity.closed == False:

                        firepipe_polygon_points = pipe_shape

                        if self.PolygonContainPolygon(poly1=self.f_poly,poly2=firepipe_polygon_points):
                            blockbua_inside_Floor = False

                            for blockbua_id, blockbua_value in self._ffi_index.records(self.bbuadct, self.f_poly, column=2):

                                if self.PolygonContainPolygon(poly1=self.f_poly, poly2=blockbua_value[2]):
                                    check_in_bua_zone = self.bua_contain_data(firepipe_polygon_points, "line")

                                    if check_in_bua_zone:

                                        fpseg_id = firepipe_entity.dxf.handle

                                        fpseg_diameter = firepipe_entity.dxf.lineweight * 0.01

                                        fpseg_width = self.inches_to_melimeter(fpseg_diameter)
                                        if fpseg_width is not None:
                                            fpdict = dict()

                                            fpdict['BUILDING_ID'] = self.b_id

                                            fpdict['BUILDING_NAME'] = self.b_name

                                            fpdict['FLOOR_ID'] = self.f_id

                                            fpdict['FLOOR_NAME'] =self.f_name

                                            fpdict['FIRE_PIPE_ID'] = fpseg_id

                                            fpdict['FIRE_PIPE_THICKNESS'] = str(fpseg_diameter)

                                            fpdict['FIRE_PIPE_WIDTH'] = str(0.0 if fpseg_width is None else fpseg_width)

                                            firepipe_Data.append(fpdict)

                                    blockbua_inside_Floor = True

                            if not blockbua_inside_Floor:

                                fpseg_id = firepipe_entity.dxf.handle

                                fpseg_diameter = firepipe_entity.dxf.lineweight * 0.01

                                fpseg_width = self.inches_to_melimeter(fpseg_diameter)
                                if fpseg_width is not None:
                                    fpdict = dict()

                                    fpdict['BUILDING_ID'] = self.b_id

                                    fpdict['BUILDING_NAME'] = self.b_name

                                    fpdict['FLOOR_ID'] = self.f_id

                                    fpdict['FLOOR_NAME'] = self.f_name

                                    fpdict['FIRE_PIPE_ID'] = fpseg_id

                                    fpdict['FIRE_PIPE_THICKNESS'] = str(fpseg_diameter)

                                    fpdict['FIRE_PIPE_WIDTH'] = str(0.0 if fpseg_width is None else fpseg_width)

                                    firepipe_Data.append(fpdict)
                    elif firepipe_entity.dxftype() == 'LWPOLYLINE' and firepipe_entity.closed == True:

                        firepipe_polygon_points = pipe_shape

                        if self.PolygonContainPolygon(poly1=self.f_poly, poly2=firepipe_polygon_points):
                            blockbua_inside_Floor = False

                            for blockbua_id, blockbua_value in self._ffi_index.records(self.bbuadct, self.f_poly, column=2):

                                if self.PolygonContainPolygon(poly1=self.f_poly, poly2=blockbua_value[2]):

                                    check_in_bua_zone = self.bua_contain_data(firepipe_polygon_points, "line")

                                    if check_in_bua_zone:

                                        fpseg_id = firepipe_entity.dxf.handle

                                        fpseg_diameter = firepipe_entity.dxf.lineweight * 0.01

                                        fpseg_width = self.inches_to_melimeter(fpseg_diameter)
                                        if fpseg_width is not None:
                                            fpdict = dict()

                                            fpdict['BUILDING_ID'] = self.b_id

                                            fpdict['BUILDING_NAME'] = self.b_name

                                            fpdict['FLOOR_ID'] = self.f_id

                                            fpdict['FLOOR_NAME'] = self.f_name

                                            fpdict['FIRE_PIPE_ID'] = fpseg_id

                                            fpdict['FIRE_PIPE_THICKNESS'] = str(fpseg_diameter)

                                            fpdict['FIRE_PIPE_WIDTH'] = str(0.0 if fpseg_width is None else fpseg_width)

                                            firepipe_Data.append(fpdict)
                                    blockbua_inside_Floor = True

                            if not blockbua_inside_Floor:

                                fpseg_id = firepipe_entity.dxf.handle

                                fpseg_diameter = firepipe_entity.dxf.lineweight * 0.01

                                fpseg_width = self.inches_to_melimeter(fpseg_diameter)
                                if fpseg_width is not None:
                                    fpdict = dict()

                                    fpdict['BUILDING_ID'] = self.b_id

                                    fpdict['BUILDING_NAME'] = self.b_name

                                    fpdict['FLOOR_ID'] = self.f_id

                                    fpdict['FLOOR_NAME'] = self.f_name

                                    fpdict['FIRE_PIPE_ID'] = fpseg_id

                                    fpdict['FIRE_PIPE_THICKNESS'] = str(fpseg_diameter)

                                    fpdict['FIRE_PIPE_WIDTH'] = str(0.0 if fpseg_width is None else fpseg_width)

                                    firepipe_Data.append(fpdict)
                    elif firepipe_entity.dxftype() == 'LINE':

                        firepipe_line_points = pipe_shape

                        if self.PolygonContainLine(poly=self.f_poly,line=firepipe_line_points):
                            blockbua_inside_Floor = False

                            for blockbua_id, blockbua_value in self._ffi_index.records(self.bbuadct, self.f_poly, column=2):

                                if self.PolygonContainPolygon(poly1=self.f_poly, poly2=blockbua_value[2]):
                                    check_in_bua_zone = self.bua_contain_data(firepipe_line_points, "line")

                                    if check_in_bua_zone:

                                        fpseg_id = firepipe_entity.dxf.handle

                                        fpseg_diameter = firepipe_entity.dxf.lineweight * 0.01

                                        fpseg_width = self.inches_to_melimeter(fpseg_diameter)
                                        if fpseg_width is not None:
                                            fpdict = dict()

                                            fpdict['BUILDING_ID'] = self.b_id

                                            fpdict['BUILDING_NAME'] = self.b_name

                                            fpdict['FLOOR_ID'] = self.f_id

                                            fpdict['FLOOR_NAME'] =self.f_name

                                            fpdict['FIRE_PIPE_ID'] = fpseg_id

                                            fpdict['FIRE_PIPE_THICKNESS'] = str(fpseg_diameter)

                                            fpdict['FIRE_PIPE_WIDTH'] = str(0.0 if fpseg_width is None else fpseg_width)

                                            firepipe_Data.append(fpdict)

                                    blockbua_inside_Floor = True

                            if not blockbua_inside_Floor:

                                fpseg_id = firepipe_entity.dxf.handle

                                fpseg_diameter = firepipe_entity.dxf.lineweight * 0.01

                                fpseg_width = self.inches_to_melimeter(fpseg_diameter)
                                if fpseg_width is not None:
                                    fpdict = dict()

                                    fpdict['BUILDING_ID'] = self.b_id

                                    fpdict['BUILDING_NAME'] = self.b_name

                                    fpdict['FLOOR_ID'] = self.f_id

                                    fpdict['FLOOR_NAME'] = self.f_name

                                    fpdict['FIRE_PIPE_ID'] = fpseg_id

                                    fpdict['FIRE_PIPE_THICKNESS'] = str(fpseg_diameter)

                                    fpdict['FIRE_PIPE_WIDTH'] = str(0.0 if fpseg_width is None else fpseg_width)

                                    firepipe_Data.append(fpdict)
            else:
                for firepipe_entity, pipe_shape in self._ffi_index.pipes(self.fp_entities, self.f_poly):
                    if firepipe_entity.dxftype() == 'LWPOLYLINE' and firepipe_entity.closed == False:

                        firepipe_polygon_points = pipe_shape

                        if self.PolygonContainPolygon(poly1=self.f_poly,poly2=firepipe_polygon_points):

                            fpseg_id = firepipe_entity.dxf.handle

                            fpseg_diameter = firepipe_entity.dxf.lineweight * 0.01

                            fpseg_width = self.inches_to_melimeter(fpseg_diameter)
                            if fpseg_width is not None:
                                fpdict = dict()

                                fpdict['BUILDING_ID'] = self.b_id

                                fpdict['BUILDING_NAME'] = self.b_name

                                fpdict['FLOOR_ID'] = self.f_id

                                fpdict['FLOOR_NAME'] =self.f_name

                                fpdict['FIRE_PIPE_ID'] = fpseg_id

                                fpdict['FIRE_PIPE_THICKNESS'] = str(fpseg_diameter)

                                fpdict['FIRE_PIPE_WIDTH'] = str(0.0 if fpseg_width is None else fpseg_width)

                                firepipe_Data.append(fpdict)
                    elif firepipe_entity.dxftype() == 'LWPOLYLINE' and firepipe_entity.closed == True:

                        firepipe_polygon_points = pipe_shape

                        if self.PolygonContainPolygon(poly1=self.f_poly,poly2=firepipe_polygon_points):

                            fpseg_id = firepipe_entity.dxf.handle

                            fpseg_diameter = firepipe_entity.dxf.lineweight * 0.01

                            fpseg_width = self.inches_to_melimeter(fpseg_diameter)
                            if fpseg_width is not None:
                                fpdict = dict()

                                fpdict['BUILDING_ID'] = self.b_id

                                fpdict['BUILDING_NAME'] = self.b_name

                                fpdict['FLOOR_ID'] = self.f_id

                                fpdict['FLOOR_NAME'] =self.f_name

                                fpdict['FIRE_PIPE_ID'] = fpseg_id

                                fpdict['FIRE_PIPE_THICKNESS'] = str(fpseg_diameter)

                                fpdict['FIRE_PIPE_WIDTH'] = str(0.0 if fpseg_width is None else fpseg_width)

                                firepipe_Data.append(fpdict)
                    elif firepipe_entity.dxftype() == 'LINE':

                        firepipe_line_points = pipe_shape

                        if self.PolygonContainLine(poly=self.f_poly, line=firepipe_line_points):

                            fpseg_id = firepipe_entity.dxf.handle

                            fpseg_diameter = firepipe_entity.dxf.lineweight * 0.01

                            fpseg_width = self.inches_to_melimeter(fpseg_diameter)
                            if fpseg_width is not None:
                                fpdict = dict()

                                fpdict['BUILDING_ID'] = self.b_id

                                fpdict['BUILDING_NAME'] = self.b_name

                                fpdict['FLOOR_ID'] = self.f_id

                                fpdict['FLOOR_NAME'] = self.f_name

                                fpdict['FIRE_PIPE_ID'] = fpseg_id

                                fpdict['FIRE_PIPE_THICKNESS'] = str(fpseg_diameter)

                                fpdict['FIRE_PIPE_WIDTH'] = str(0.0 if fpseg_width is None else fpseg_width)

                                firepipe_Data.append(fpdict)




        except Exception:
            logging.error(traceback.print_exc())
        return firepipe_Data

    def FDContainsFloor(self):

        FireDoorList = []
        try:
            FireDoor_List = set()

            fname = self.f_name.lower().replace(" ", "")

            if any(fn in fname for fn in ("basement", "cellar", "basements","podium")):

                for FireDoor_id, FireDoorLabelPoly in self._ffi_index.records(self.fddict, self.f_poly):
                    # Check if FireDoorLabelPoly[1] is not None before proceeding
                    # if FireDoorLabelPoly[1] is not None and ( self.f_poly.contains(FireDoorLabelPoly[1]) or self.f_poly.touches(FireDoorLabelPoly[1]) or round(self.f_poly.distance(FireDoorLabelPoly[1]), 1) == 0.0 ):
                    if FireDoorLabelPoly[1] is not None and self.PolygonContainPolygon(poly1=self.f_poly,poly2=FireDoorLabelPoly[1]):
                        blockbua_inside_Floor = False

                        for blockbua_id, blockbua_value in self._ffi_index.records(self.bbuadct, self.f_poly, column=2):

                            if self.PolygonContainPolygon(poly1=self.f_poly, poly2=blockbua_value[2]):
                                check_in_bua_zone = self.bua_contain_data(FireDoorLabelPoly[1], "polygon")

                                if check_in_bua_zone:

                                    Conatiner_Id = "None"
                                    Conatiner_Name = "None"
                                    Conatiner_Area = 0.0

                                    for Multiple_layer_dict in self.mlpdict:

                                        for Conatiner_id, ConatinerLabelPoly in self._ffi_index.records(Multiple_layer_dict, FireDoorLabelPoly[1]):

                                            # Ensure both ConatinerLabelPoly[1] and FireDoorLabelPoly[1] are not None
                                            if ( Conatiner_id not in FireDoor_List and FireDoor_id not in FireDoor_List and ConatinerLabelPoly[1] is not None and FireDoorLabelPoly[1] is not None ):
                                                # Check for 'touches' and 'distance' conditions
                                                if round( ConatinerLabelPoly[1].distance(FireDoorLabelPoly[1]), 1) == 0.0:
                                                    container_area = round(ConatinerLabelPoly[1].area, 2)
                                                    Conatiner_Id = Conatiner_id
                                                    Conatiner_Name = ConatinerLabelPoly[0]
                                                    Conatiner_Area = container_area
                                                    FireDoor_List.add(Conatiner_id)
                                                    FireDoor_List.add(FireDoor_id)
                                                    break

                                    FiredoorDict = {
                                        'BUILDING_ID': self.b_id,
                                        'BUILDING_LABEL': self.b_name,
                                        'FLOOR_ID': self.f_id,
                                        'FLOOR_LABEL': self.f_name,
                                        'CONTAINER_ID': Conatiner_Id,
                                        'CONTAINER_NAME': Conatiner_Name,
                                        'CONTAINER_AREA': str(Conatiner_Area),
                                        'FIRE_DOOR_ID': FireDoor_id,
                                        'FIRE_DOOR_LABEL': "None" if FireDoorLabelPoly is None else FireDoorLabelPoly[0],
                                        'FIRE_DOOR_WIDTH': str(0.0 if FireDoorLabelPoly is None else FireDoorLabelPoly[3])
                                    }
                                    FireDoorList.append(FiredoorDict)
                                blockbua_inside_Floor = True
                        if not blockbua_inside_Floor:

                            Conatiner_Id = "None"
                            Conatiner_Name = "None"
                            Conatiner_Area = 0.0

                            for Multiple_layer_dict in self.mlpdict:
                                for Conatiner_id, ConatinerLabelPoly in self._ffi_index.records(Multiple_layer_dict, FireDoorLabelPoly[1]):

                                    # Ensure both ConatinerLabelPoly[1] and FireDoorLabelPoly[1] are not None
                                    if (Conatiner_id not in FireDoor_List and FireDoor_id not in FireDoor_List and
                                            ConatinerLabelPoly[1] is not None and FireDoorLabelPoly[1] is not None):
                                        # Check for 'touches' and 'distance' conditions
                                        if round(ConatinerLabelPoly[1].distance(FireDoorLabelPoly[1]), 1) == 0.0:
                                            container_area = round(ConatinerLabelPoly[1].area, 2)
                                            Conatiner_Id = Conatiner_id
                                            Conatiner_Name = ConatinerLabelPoly[0]
                                            Conatiner_Area = container_area
                                            FireDoor_List.add(Conatiner_id)
                                            FireDoor_List.add(FireDoor_id)
                                            break

                            FiredoorDict = {
                                'BUILDING_ID': self.b_id,
                                'BUILDING_LABEL': self.b_name,
                                'FLOOR_ID': self.f_id,
                                'FLOOR_LABEL': self.f_name,
                                'CONTAINER_ID': Conatiner_Id,
                                'CONTAINER_NAME': Conatiner_Name,
                                'CONTAINER_AREA': str(Conatiner_Area),
                                'FIRE_DOOR_ID': FireDoor_id,
                                'FIRE_DOOR_LABEL': "None" if FireDoorLabelPoly is None else FireDoorLabelPoly[0],
                                'FIRE_DOOR_WIDTH': str(0.0 if FireDoorLabelPoly is None else FireDoorLabelPoly[3])
                            }
                            FireDoorList.append(FiredoorDict)

            else:

                for FireDoor_id, FireDoorLabelPoly in self._ffi_index.records(self.fddict, self.f_poly):
                    if FireDoorLabelPoly[1] is not None and self.PolygonContainPolygon(poly1=self.f_poly,
                                                                                       poly2=FireDoorLabelPoly[1]):
                        Conatiner_Id = "None"
                        Conatiner_Name = "None"
                        Conatiner_Area = 0.0

                        for Multiple_layer_dict in self.mlpdict:
                            for Conatiner_id, ConatinerLabelPoly in self._ffi_index.records(Multiple_layer_dict, FireDoorLabelPoly[1]):
                                # Ensure both ConatinerLabelPoly[1] and FireDoorLabelPoly[1] are not None
                                if (Conatiner_id not in FireDoor_List and FireDoor_id not in FireDoor_List and
                                        ConatinerLabelPoly[1] is not None and FireDoorLabelPoly[1] is not None):
                                    # Check for 'touches' and 'distance' conditions
                                    if round(ConatinerLabelPoly[1].distance(FireDoorLabelPoly[1]), 1) == 0.0:
                                        container_area = round(ConatinerLabelPoly[1].area, 2)
                                        Conatiner_Id = Conatiner_id
                                        Conatiner_Name = ConatinerLabelPoly[0]
                                        Conatiner_Area = container_area
                                        FireDoor_List.add(Conatiner_id)
                                        FireDoor_List.add(FireDoor_id)
                                        break

                        FiredoorDict = {
                            'BUILDING_ID': self.b_id,
                            'BUILDING_LABEL': self.b_name,
                            'FLOOR_ID': self.f_id,
                            'FLOOR_LABEL': self.f_name,
                            'CONTAINER_ID': Conatiner_Id,
                            'CONTAINER_NAME': Conatiner_Name,
                            'CONTAINER_AREA': str(Conatiner_Area),
                            'FIRE_DOOR_ID': FireDoor_id,
                            'FIRE_DOOR_LABEL': "None" if FireDoorLabelPoly is None else FireDoorLabelPoly[0],
                            'FIRE_DOOR_WIDTH': str(0.0 if FireDoorLabelPoly is None else FireDoorLabelPoly[3])
                        }
                        FireDoorList.append(FiredoorDict)

        except Exception:
            logging.error(traceback.print_exc())

        return FireDoorList

    def ComprtContainsFloor(self):

        CompartmentationList = []
        try:

            for Compartmentation_id, CompartmentationLabelPoly in self._ffi_index.records(self.cmpdict, self.f_poly):

                # if self.f_poly.contains(CompartmentationLabelPoly[1]) == True or self.f_poly.touches(CompartmentationLabelPoly[1]) == True or round(self.f_poly.distance(CompartmentationLabelPoly[1]), 1) == 0.0:
                if self.PolygonContainPolygon(poly1= self.f_poly,poly2=CompartmentationLabelPoly[1]):

                    CpInCompart = self.CheckParkingInCompart(CompartmentationLabelPoly[1],self.pdict)

                    CompartmentationDict = dict()

                    CompartmentationDict['BUILDING_ID'] = self.b_id

                    CompartmentationDict['BUILDING_LABEL'] = self.b_name

                    CompartmentationDict['FLOOR_ID'] = self.f_id

                    CompartmentationDict['FLOOR_LABEL'] = self.f_name

                    CompartmentationDict['COMPARTMENTATION_ID'] = Compartmentation_id

                    CompartmentationDict['COMPARTMENTATION_LABEL'] = ("None" if CompartmentationLabelPoly is None else (CompartmentationLabelPoly[0].replace("\n"," ")))

                    CompartmentationDict['COMPARTMENTATION_AREA'] = str(0.0 if CompartmentationLabelPoly is None else round(CompartmentationLabelPoly[1].area, 2))

                    CompartmentationDict['CP_PARKING'] = str(CpInCompart)

                    CompartmentationList.append(CompartmentationDict)
        except Exception:
            logging.error(traceback.print_exc())
        return CompartmentationList

    def FTContainsFloor(self):
        rows = []
        try:
            if not self.ftdict:
                return rows
            index = getattr(self, "_ffi_index", None) or _FFIDataIndex()
            fname = self.f_name.lower().replace(" ", "")
            special = any(fn in fname for fn in ("basement", "cellar", "basements", "podium"))
            floor_area_count = None

            def in_built_up_area(tower):
                return any(
                    self.PolygonContainPolygon(poly1=area, poly2=tower)
                    for area in index.areas_near(self.bbuadct, tower)
                )

            def repetitions(tower):
                nonlocal floor_area_count
                if not special or floor_area_count == 0:
                    yield 1
                    return
                if floor_area_count is not None:
                    if in_built_up_area(tower):
                        yield from range(1, floor_area_count + 1)
                    return

                # A tower meeting any built-up area repeats once for each area
                # matching the floor. Emit in order even if a later record is bad.
                floor_area_count = 0
                for area in index.areas_near(self.bbuadct, self.f_poly):
                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=area):
                        if floor_area_count == 0:
                            inside = in_built_up_area(tower)
                        floor_area_count += 1
                        if inside:
                            yield floor_area_count
                if floor_area_count == 0:
                    yield 1

            def blocks_in_tower(tower, layer, entities):
                def records():
                    for entity in entities:
                        if entity.dxftype() == "INSERT":
                            yield entity.dxf.handle, entity.dxf.name, index.insertion(entity)

                nearby = index.near(layer, tower, records, lambda record: record[2])
                for (handle, name, point), _ in nearby:
                    if self.PolygonContainPoint(poly=tower, point=point):
                        yield handle, name

            def lift_records():
                for lift_id, value in self.ldict.items():
                    yield lift_id, value[0].replace("\n", " "), value[1]

            def tower_contents(tower_id, tower_label, tower):
                group = []

                def add(kind, handle, name):
                    group.append({
                        "BUILDING_ID": self.b_id,
                        "BUILDING_LABEL": self.b_name,
                        "FLOOR_ID": self.f_id,
                        "FLOOR_LABEL": self.f_name,
                        "FIRE_TOWER_ID": tower_id,
                        "FIRE_TOWER_LABEL": tower_label,
                        kind + "_ID": handle,
                        kind + "_NAME": name,
                    })

                # Search the entire tower, including parts outside the floor.
                # Keep source order within each of the four original groups.
                for handle, name in blocks_in_tower(tower, "tower_sprinklers", self.sprinkler):
                    add("SPRINKLER", handle, name)
                for handle, name in blocks_in_tower(tower, "tower_installations", self.ffi):
                    add("FIRE_FIGHTING", handle, name)

                stairs = index.near("tower_stairs", tower, self.stdict.items, lambda item: item[1][1])
                for (stair_id, value), _ in stairs:
                    if self.PolygonContainPoint(poly=tower, point=value[1]):
                        add("STAIRCASE", stair_id, value[0])

                lifts = index.near("tower_lifts", tower, lift_records, lambda record: record[2])
                for (lift_id, name, polygon), _ in lifts:
                    if self.PolygonContainPolygon(poly1=tower, poly2=polygon):
                        add("LIFT", lift_id, name)
                return group

            towers = index.near("fire_towers", self.f_poly, self.ftdict.items, lambda item: item[1][1])
            for (tower_id, value), _ in towers:
                tower = value[1]
                if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=tower):
                    continue
                for copy_number in repetitions(tower):
                    if copy_number == 1:
                        group = tower_contents(tower_id, value[0], tower)
                        rows.extend(group)
                    else:
                        rows.extend(row.copy() for row in group)
        except Exception:
            logging.error(traceback.print_exc())
        return rows

    def FCMDContainsFloor(self):

        FireCommandList = []
        try:

            fname = self.f_name.lower().replace(" ", "")

            if any(fn in fname for fn in ("basement", "cellar", "basements","podium")):

                for FireCommand_id, FireCommandLabelPoly in self._ffi_index.records(self.fcdict, self.f_poly):

                    if self.PolygonContainPolygon(poly1=self.f_poly,poly2=FireCommandLabelPoly[1]):
                        blockbua_inside_Floor = False

                        for blockbua_id, blockbua_value in self._ffi_index.records(self.bbuadct, self.f_poly, column=2):

                            if self.PolygonContainPolygon(poly1=self.f_poly, poly2=blockbua_value[2]):

                                check_in_bua_zone = self.bua_contain_data(FireCommandLabelPoly[1], "polygon")

                                if check_in_bua_zone:

                                    FireCommandDict = dict()

                                    FireCommandDict['BUILDING_ID'] = self.b_id

                                    FireCommandDict['BUILDING_LABEL'] = self.b_name

                                    FireCommandDict['FLOOR_ID'] = self.f_id

                                    FireCommandDict['FLOOR_LABEL'] = self.f_name

                                    FireCommandDict['FIRE_COMMAND_ID'] = FireCommand_id

                                    FireCommandDict['FIRE_COMMAND_LABEL'] = FireCommandLabelPoly[0]

                                    FireCommandList.append(FireCommandDict)
                                blockbua_inside_Floor = True

                        if not blockbua_inside_Floor:

                            FireCommandDict = dict()

                            FireCommandDict['BUILDING_ID'] = self.b_id

                            FireCommandDict['BUILDING_LABEL'] = self.b_name

                            FireCommandDict['FLOOR_ID'] = self.f_id

                            FireCommandDict['FLOOR_LABEL'] = self.f_name

                            FireCommandDict['FIRE_COMMAND_ID'] = FireCommand_id

                            FireCommandDict['FIRE_COMMAND_LABEL'] = FireCommandLabelPoly[0]

                            FireCommandList.append(FireCommandDict)

            else:

                for FireCommand_id, FireCommandLabelPoly in self._ffi_index.records(self.fcdict, self.f_poly):

                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=FireCommandLabelPoly[1]):
                        FireCommandDict = dict()

                        FireCommandDict['BUILDING_ID'] = self.b_id

                        FireCommandDict['BUILDING_LABEL'] = self.b_name

                        FireCommandDict['FLOOR_ID'] = self.f_id

                        FireCommandDict['FLOOR_LABEL'] = self.f_name

                        FireCommandDict['FIRE_COMMAND_ID'] = FireCommand_id

                        FireCommandDict['FIRE_COMMAND_LABEL'] = FireCommandLabelPoly[0]

                        FireCommandList.append(FireCommandDict)
        except Exception:
            logging.error(traceback.print_exc())
        return FireCommandList

    def STContainsFloor(self):

        StairCaseList = []

        try:

            index = getattr(self, "_ffi_index", None) or _FFIDataIndex()
            fname = self.f_name.lower().replace(" ", "")

            if any(fn in fname for fn in ("basement", "cellar", "basements", "stilt","podium")):

                for StairCase_id, StairCaseLabelPoly in index.records(self.stdict, self.f_poly):

                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=StairCaseLabelPoly[1]):
                        blockbua_inside_Floor = False

                        for blockbua_id, blockbua_value in index.records(self.bbuadct, self.f_poly, column=2):

                            if self.PolygonContainPolygon(poly1=self.f_poly, poly2=blockbua_value[2]):
                                check_in_bua_zone = self.bua_contain_data(StairCaseLabelPoly[1], "polygon")

                                if check_in_bua_zone:

                                    StairCaseDict = dict()

                                    StairCaseDict['BUILDING_ID'] = self.b_id

                                    StairCaseDict['BUILDING_LABEL'] = self.b_name

                                    StairCaseDict['FLOOR_ID'] = self.f_id

                                    StairCaseDict['FLOOR_LABEL'] = self.f_name

                                    StairCaseDict['OCCUPANCY_TYPE'] = "Parking"

                                    StairCaseDict['STAIR_CASE_ID'] = StairCase_id

                                    StairCaseDict['STAIR_CASE_LABEL'] = StairCaseLabelPoly[0]

                                    StairCaseDict['STAIR_CASE_WIDTH'] = str(StairCaseLabelPoly[2])

                                    StairCaseList.append(StairCaseDict)

                                blockbua_inside_Floor = True

                        if not blockbua_inside_Floor:

                            StairCaseDict = dict()

                            StairCaseDict['BUILDING_ID'] = self.b_id

                            StairCaseDict['BUILDING_LABEL'] = self.b_name

                            StairCaseDict['FLOOR_ID'] = self.f_id

                            StairCaseDict['FLOOR_LABEL'] = self.f_name

                            StairCaseDict['OCCUPANCY_TYPE'] = "Parking"

                            StairCaseDict['STAIR_CASE_ID'] = StairCase_id

                            StairCaseDict['STAIR_CASE_LABEL'] = StairCaseLabelPoly[0]

                            StairCaseDict['STAIR_CASE_WIDTH'] = str(StairCaseLabelPoly[2])

                            StairCaseList.append(StairCaseDict)

            else:

                StairCaseList = []
                resi_stair_ids = set()  #  storing staircase IDs already added for residential commercial industrial special Open_terrace

                # ----------- residential commercial industrial special Open_terrace Occupancies -----------
                for Occupancy_id, OccupancyPoly in index.records(self.stair_in_resi_comm_ind_spe_terr, self.f_poly, column=2):
                    if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=OccupancyPoly[2]):
                        continue

                    for StairCase_id, StairCaseLabelPoly in index.records(self.stdict, OccupancyPoly[2]):
                        if OccupancyPoly[2].contains(StairCaseLabelPoly[1]):
                            StairCaseDict = {
                                'BUILDING_ID': self.b_id,
                                'BUILDING_LABEL': self.b_name,
                                'FLOOR_ID': self.f_id,
                                'FLOOR_LABEL': self.f_name,
                                'OCCUPANCY_TYPE': OccupancyPoly[1],
                                'STAIR_CASE_ID': StairCase_id,
                                'STAIR_CASE_LABEL': StairCaseLabelPoly[0],
                                'STAIR_CASE_WIDTH': str(StairCaseLabelPoly[2]),
                            }
                            StairCaseList.append(StairCaseDict)
                            resi_stair_ids.add(StairCase_id)  #  mark this staircase ID as already added

                # ----------- Podium and Parking Occupancies -----------
                for Occupancy_id, OccupancyPoly in index.records(self.stair_in_poduim_parking, self.f_poly, column=2):
                    if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=OccupancyPoly[2]):
                        continue

                    for StairCase_id, StairCaseLabelPoly in index.records(self.stdict, OccupancyPoly[2]):
                        #not add if already added under Residential
                        if StairCase_id in resi_stair_ids:
                            continue

                        if OccupancyPoly[2].contains(StairCaseLabelPoly[1]):
                            StairCaseDict = {
                                'BUILDING_ID': self.b_id,
                                'BUILDING_LABEL': self.b_name,
                                'FLOOR_ID': self.f_id,
                                'FLOOR_LABEL': self.f_name,
                                'OCCUPANCY_TYPE': OccupancyPoly[1],
                                'STAIR_CASE_ID': StairCase_id,
                                'STAIR_CASE_LABEL': StairCaseLabelPoly[0],
                                'STAIR_CASE_WIDTH': str(StairCaseLabelPoly[2]),
                            }
                            StairCaseList.append(StairCaseDict)


        except Exception:
            logging.error(traceback.print_exc())
        return StairCaseList

    '''
    def STContainsFloor(self):

        StairCaseList = []

        try:

            fname = self.f_name.lower().replace(" ", "")

            if any(fn in fname for fn in ("basement", "cellar", "basements", "stilt","podium")):

                for StairCase_id, StairCaseLabelPoly in self._ffi_index.records(self.stdict, self.f_poly):

                    if self.PolygonContainPolygon(poly1=self.f_poly, poly2=StairCaseLabelPoly[1]):

                        check_in_bua_zone = self.bua_contain_data(StairCaseLabelPoly[1], "polygon")

                        if check_in_bua_zone:

                            StairCaseDict = dict()

                            StairCaseDict['BUILDING_ID'] = self.b_id

                            StairCaseDict['BUILDING_LABEL'] = self.b_name

                            StairCaseDict['FLOOR_ID'] = self.f_id

                            StairCaseDict['FLOOR_LABEL'] = self.f_name

                            StairCaseDict['OCCUPANCY_TYPE'] = "Parking"

                            StairCaseDict['STAIR_CASE_ID'] = StairCase_id

                            StairCaseDict['STAIR_CASE_LABEL'] = StairCaseLabelPoly[0]

                            StairCaseDict['STAIR_CASE_WIDTH'] = str(StairCaseLabelPoly[2])

                            StairCaseList.append(StairCaseDict)

                        else:

                            StairCaseDict = dict()

                            StairCaseDict['BUILDING_ID'] = self.b_id

                            StairCaseDict['BUILDING_LABEL'] = self.b_name

                            StairCaseDict['FLOOR_ID'] = self.f_id

                            StairCaseDict['FLOOR_LABEL'] = self.f_name

                            StairCaseDict['OCCUPANCY_TYPE'] = "Parking"

                            StairCaseDict['STAIR_CASE_ID'] = StairCase_id

                            StairCaseDict['STAIR_CASE_LABEL'] = StairCaseLabelPoly[0]

                            StairCaseDict['STAIR_CASE_WIDTH'] = str(StairCaseLabelPoly[2])

                            StairCaseList.append(StairCaseDict)

            else:

                StairCaseList = []
                resi_stair_ids = set()  #  storing staircase IDs already added for residential commercial industrial special Open_terrace

                # ----------- residential commercial industrial special Open_terrace Occupancies -----------
                for Occupancy_id, OccupancyPoly in self._ffi_index.records(self.stair_in_resi_comm_ind_spe_terr, self.f_poly, column=2):
                    if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=OccupancyPoly[2]):
                        continue

                    for StairCase_id, StairCaseLabelPoly in self._ffi_index.records(self.stdict, OccupancyPoly[2]):
                        if OccupancyPoly[2].contains(StairCaseLabelPoly[1]):
                            StairCaseDict = {
                                'BUILDING_ID': self.b_id,
                                'BUILDING_LABEL': self.b_name,
                                'FLOOR_ID': self.f_id,
                                'FLOOR_LABEL': self.f_name,
                                'OCCUPANCY_TYPE': OccupancyPoly[1],
                                'STAIR_CASE_ID': StairCase_id,
                                'STAIR_CASE_LABEL': StairCaseLabelPoly[0],
                                'STAIR_CASE_WIDTH': str(StairCaseLabelPoly[2]),
                            }
                            StairCaseList.append(StairCaseDict)
                            resi_stair_ids.add(StairCase_id)  #  mark this staircase ID as already added

                # ----------- Podium and Parking Occupancies -----------
                staircase_priority_map = {}  #  track best occupancy per staircase

                for Occupancy_id, OccupancyPoly in self._ffi_index.records(self.stair_in_poduim_parking, self.f_poly, column=2):
                    if not self.PolygonContainPolygon(poly1=self.f_poly, poly2=OccupancyPoly[2]):
                        continue

                    occ_type = OccupancyPoly[1].lower()

                    for StairCase_id, StairCaseLabelPoly in self._ffi_index.records(self.stdict, OccupancyPoly[2]):
                        # not add if already added under Residential
                        if StairCase_id in resi_stair_ids:
                            continue

                        if OccupancyPoly[2].contains(StairCaseLabelPoly[1]):

                            #  Priority logic
                            if StairCase_id in staircase_priority_map:
                                prev_type = staircase_priority_map[StairCase_id][1].lower()

                                # If already parking → skip everything
                                if "parking" in prev_type:
                                    continue

                                # If current is parking → overwrite podium
                                if "parking" in occ_type:
                                    staircase_priority_map[StairCase_id] = OccupancyPoly

                            else:
                                # first time assignment
                                staircase_priority_map[StairCase_id] = OccupancyPoly

                # ----------- Final Append -----------
                for StairCase_id, OccupancyPoly in staircase_priority_map.items():
                    StairCaseLabelPoly = self.stdict[StairCase_id]

                    StairCaseDict = {
                        'BUILDING_ID': self.b_id,
                        'BUILDING_LABEL': self.b_name,
                        'FLOOR_ID': self.f_id,
                        'FLOOR_LABEL': self.f_name,
                        'OCCUPANCY_TYPE': OccupancyPoly[1],
                        'STAIR_CASE_ID': StairCase_id,
                        'STAIR_CASE_LABEL': StairCaseLabelPoly[0],
                        'STAIR_CASE_WIDTH': str(StairCaseLabelPoly[2]),
                    }
                    StairCaseList.append(StairCaseDict)


        except Exception:
            logging.error(traceback.print_exc())
        return StairCaseList
    '''

    def LDContainsFloor(self):
        LiftD_list = []

        for lift_id, lift_poly in self._ffi_index.records(self.ldict, self.f_poly):
            lift_name = lift_poly[0].replace("\n"," ")
            if  self.PolygonContainPoint(poly=self.f_poly, point=lift_poly[1]):

                Lift_d_name = "None"
                lift_touches = "No"

                for LiftD_ID, LiftD_Poly in self._ffi_index.records(self.LiftDoorDict, lift_poly[1]):
                    # If polygon touches or distance is 0
                    if lift_poly[1].touches(LiftD_Poly[1]) or round(lift_poly[1].distance(LiftD_Poly[1]),2) == 0.0:
                        lift_touches = "Yes"
                        Lift_d_name = LiftD_Poly[0]
                        break

                lift_door_dict = {
                    "BUILDING_ID": self.b_id,
                    "BUILDING_NAME": self.b_name,
                    "FLOOR_ID": self.f_id,
                    "FLOOR_LABEL": self.f_name,
                    "LIFT_ID": lift_id,
                    "LIFT_NAME": lift_name,
                    "LIFT_DOOR_NAME": Lift_d_name,
                    "LIFT_TOUCHES_LIFT_DOOR": lift_touches
                }

                LiftD_list.append(lift_door_dict)

        return LiftD_list

    def get_tot_area(self,blockbua_poly,list_poly):

        tot_area=0.0

        for _, poly in self._ffi_index.records(list_poly, blockbua_poly, column=2):

            if self.PolygonContainPolygon(poly1=blockbua_poly,poly2=poly[2]):

                poly_area=round(poly[2].area,2)

                tot_area+=poly_area

        return round(tot_area,2)

    def get_blockbua_data(self):

        block_bua_list=[]

        for blockbua_id, blockbua_poly in self._ffi_index.records(self.bbuadct, self.f_poly, column=2):

            if self.PolygonContainPolygon(poly1=self.f_poly,poly2=blockbua_poly[2]):

                blockbua_poly=blockbua_poly[2]

                blockbua_area=round(blockbua_poly.area,2)

                tot_venti_area=self.get_tot_area(blockbua_poly,self.ventilst)
                tot_void_area=self.get_tot_area(blockbua_poly,self.voidlst)
                tot_acce_area=self.get_tot_area(blockbua_poly,self.accelst)

                block_bua={
                    "BLDG_ID":self.b_id,
                    "BLDG_LABEL":self.b_name,
                    "FLOOR_ID":self.f_id,
                    "FLOOR_LABEL":self.f_name,
                    "BLOCK_BUA_ID":blockbua_id,
                    "BLOCK_BUA_AREA":str(blockbua_area),
                    "TOT_VENTILATION_AREA":str(tot_venti_area),
                    "TOT_VOID_AREA":str(tot_void_area),
                    "TOT_ACCESSORYUSE_AREA":str(tot_acce_area)
                }
                block_bua_list.append(block_bua)

        return block_bua_list

    def get_fb_data(self):

        fb_data = dict()

        fname = self.f_name.lower().replace(" ", "")

        if any(fn in fname for fn in ("basement", "cellar", "basements","ground","stilt","podium")):

            logging.info(f"Processing  Sprinkler Data in ...{self.f_name} For {self.b_name}")
            step49_start = time.perf_counter()
            sprinkler_block_pts = self.FloorContains_Sprinkler(self.f_poly)
            containerData,parking_data = self.FloorContainsData(self.f_poly)
            SprinklerContainData = self.BasementFContains_Sprinkler(containerData,parking_data,sprinkler_block_pts,self.f_poly)
            sp_data=self.SprinklerData(SprinklerContainData)
            fb_data["sprinkler_data"] = sp_data
            logging.info(f"Processed Sprinkler data {time.perf_counter() - step49_start:.2f} sec.")

        else:
            logging.info(f"Processing  Sprinkler Data in ...{self.f_name} For {self.b_name}")
            step49_start = time.perf_counter()
            sprinkler_block_ptsx = self.FloorContains_Sprinkler(self.f_poly)
            containerDatax,_ = self.FloorContainsData(self.f_poly)
            SprinklerContainDatax = self.NormalFContains_Sprinkler(containerDatax ,sprinkler_block_ptsx,self.f_poly)
            sp_datax = self.SprinklerData(SprinklerContainDatax)
            fb_data["sprinkler_data"] = sp_datax
            logging.info(f"Processed Sprinkler data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'Travel Distance Data Processing in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        td_data=self.TDistanceData()
        logging.info(f"Processed Travel Distance  Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'FireFitting Data  Processing in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        ffi_data=self.FFIData()
        logging.info(f"Processed FireFitting Data data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'HeaderPipe Data start in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        hp_data=self.HeaderPipeData()
        logging.info(f"Processed Header Pipe Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'FirePipe Data start in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        fp_data=self.FirePipe()
        logging.info(f"Processed FirePipe Data {time.perf_counter() - step49_start:.2f} sec.")


        logging.info(f'Fire Door Data start in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        fd_data=self.FDContainsFloor()
        logging.info(f"Processed Fire Door Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'Compartmentation Data start in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        compart_data=self.ComprtContainsFloor()
        logging.info(f"Processed Compartmentation Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'FireTower Data  start in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        ft_data=self.FTContainsFloor()
        logging.info(f"Processed FireTower Data{time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'FireCommand Data start in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        fc_data=self.FCMDContainsFloor()
        logging.info(f"Processed FireCommand Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'StairCase Data  start in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        st_data=self.STContainsFloor()
        logging.info(f"Processed FireCommand  Data {time.perf_counter() - step49_start:.2f} sec.")


        logging.info(f'FireWall start Data in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        fw_data=self.FWContainsFloor()
        logging.info(f"Processed FireWall Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'Fire Shaft start Data in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        fs_data=self.FSContainsFloor()
        logging.info(f"Processed Fire Shaft Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'AccessoryUse start Data in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        ause_data=self.AUseContainsFloor()
        logging.info(f"Processed AccessoryUse Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'FireFighting Installation Data start in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        ffp_data=self.FFContainsFloor()
        logging.info(f"Processed FireFighting Installation Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'Lift Door Data start in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        lift_d_data=self.LDContainsFloor()
        logging.info(f"Processed Lift Door Data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f'Black Bua Zone start Data in {self.f_name} For {self.b_name} ... ')
        step49_start = time.perf_counter()
        buablock_data=self.get_blockbua_data()
        logging.info(f"Processed Black Bua Zone Data {time.perf_counter() - step49_start:.2f} sec.")

        fb_data["td_data"] = td_data
        fb_data["ffi_data"] = ffi_data
        fb_data["hp_data"] = hp_data
        fb_data["fp_data"] = fp_data
        fb_data["fd_data"] = fd_data
        fb_data["compart_data"] = compart_data
        fb_data["ft_data"] = ft_data
        fb_data["fc_data"] = fc_data
        fb_data["st_data"] = st_data
        fb_data["fw_data"] = fw_data
        fb_data["fs_data"] = fs_data
        fb_data["ause_data"] = ause_data
        fb_data["ffp_data"] = ffp_data
        fb_data["lift_d_data"] = lift_d_data
        fb_data["bbua_data"] = buablock_data
        return fb_data

class AllFireBuildingsData:

    def __init__(self, msp):
        from ezdxf.query import EntityQuery
        from heapq import merge

        # Group once. A layer may occur in more than one independent selection.
        by_layer = {}
        inserts = []
        for position, entity in enumerate(msp):
            layer = getattr(entity.dxf, "layer", None)
            by_layer.setdefault(layer, []).append((position, entity))
            if entity.dxftype() == "INSERT":
                inserts.append(entity)

        def select(layers, kinds="*"):
            if isinstance(layers, str):
                rows = by_layer.get(layers, ())
            else:
                # Merge by drawing position, not by layer name.
                rows = merge(*(by_layer.get(name, ()) for name in layers))
            return EntityQuery((entity for _, entity in rows), kinds)

        self.BuildingLayer = select('_BuildingName')
        self.FloorLayer = select('_Floor')
        self.sprinkler = select('_Sprinkler', 'INSERT')
        self.FiregateHeight = select('_PrintAdditionalDetail', 'INSERT')
        self.FireGateLayer = select('_Fire Gate')
        self.travel_distance = select('_Travel Distance')
        self.HeaderPipe = select('_Header Pipe')
        self.FirePipeEntities = select(('_Fire Fighting Pipe', '_Branch Pipe'))
        self.FireDoor = select('_Fire Door')
        self.RefugeArea = select('_RefugeArea')
        self.cp_parking = select('_Parking', 'MTEXT TEXT LWPOLYLINE')
        self.compartmentation = select('_Compartmentation')
        self.lift = select('_Lift')
        self.liftdoor = select('_LiftDoor', 'INSERT')
        self.staircase = select('_StairCase')
        self.DoubleHeight = select('_DoubleHeight')
        self.FireTower = select('_FireTower')
        self.Room_Data = select('_Room')
        self.AccessoryUse_Data = select('_AccessoryUse')
        self.FireCommand = select('_Fire Command Center')
        self.Fire_wall = select('_FireWall')
        self.firefittingInstallation = select('_Fire Fighting Installation')
        self.Fire_Shaft = select('_Fire Shaft')
        self.CarpetArea = select('_CarpetArea')
        self.Insert_block = EntityQuery(inserts)
        self.multiple_layerentities = select(('_CommBUAOutline', '_ResiBUAOutline', '_IndBUAOutline', '_SpecialUseBUAOutline', '_Terrace'), 'TEXT MTEXT LWPOLYLINE')
        self.resi_comm_ind_spe_terr_bua_Layer = select(('_CommBUAOutline', '_ResiBUAOutline', '_IndBUAOutline', '_SpecialUseBUAOutline', '_Terrace'), 'TEXT MTEXT LWPOLYLINE')
        self.podium_parking_Layer = select(('_Podium', '_Parking'), 'LWPOLYLINE MTEXT TEXT')
        self.FloorInSectionEntities = select('_FloorInSection', 'TEXT MTEXT LWPOLYLINE')
        self.SectionEntities = select('_Section', 'TEXT MTEXT LWPOLYLINE')
        self.GLEntities = select('_GroundLevel', 'TEXT MTEXT LWPOLYLINE')
        self.ResiBuaCircleEntities = select('_ResiBUAOutline', 'INSERT')
        self.FloorCircleEntities = select('_Floor', 'INSERT')
        self.SitePlanDataEntities = select('_SitePlan', 'TEXT MTEXT LWPOLYLINE')
        self.ProposedWorkEntities = select('_ProposedWork', 'TEXT MTEXT LWPOLYLINE')
        self.FireDrivewayEntities = select('_Fire Driveway', 'TEXT MTEXT LWPOLYLINE')
        self.PassageEntities = select('_Passage', 'TEXT MTEXT LWPOLYLINE')
        self.BlockBUAEntities = select('_Block BUA Zone', 'LWPOLYLINE TEXT MTEXT')
        self.VentilationEntities = select('_VentilationShaft', 'LWPOLYLINE TEXT MTEXT')
        self.VoidEntities = select('_SlabCutoutVoid', 'LWPOLYLINE TEXT MTEXT')
        self.AccessoryEntities = select('_AccessoryUse', 'LWPOLYLINE TEXT MTEXT')
        self.StairCaseBlock = select('_StairCase', 'INSERT')
        self.FireDoorBlock = select('_Fire Door', 'INSERT')
        self.commbuaLayer = select('_CommBUAOutline', 'LWPOLYLINE MTEXT TEXT')
        self.resibuaLayer = select('_ResiBUAOutline', 'LWPOLYLINE MTEXT TEXT')
        self.indbuaLayer = select('_IndBUAOutline', 'LWPOLYLINE MTEXT TEXT')
        self.speubuaLayer = select('_SpecialUseBUAOutline', 'LWPOLYLINE MTEXT TEXT')
        self.BalconyLayer = select('_Balcony', 'LWPOLYLINE MTEXT TEXT')
        self.terraceLayer = select('_Terrace', 'LWPOLYLINE MTEXT TEXT')
        self.FireWallEntities = select('_FireWall', 'LWPOLYLINE TEXT MTEXT')
        self.Room_layer = select('_Room', 'LWPOLYLINE TEXT MTEXT')
        self.Door_layer = select('_Door', 'LWPOLYLINE TEXT MTEXT')
        self.window_layer = select('_Window', 'LWPOLYLINE TEXT MTEXT')
        self.plot_layer = select('_Plot', 'LWPOLYLINE TEXT MTEXT')


    def RoomLayerDict(self, RoomData):

        RoomDict = dict()
        try:
            polygon_entities = [Room_poly for Room_poly in RoomData if
                                Room_poly.dxftype() == 'LWPOLYLINE' and Room_poly.closed]
            text_entities = [Room_text for Room_text in RoomData if Room_text.dxftype() in ("TEXT", "MTEXT")]

            label_index = _FFIDataIndex()

            def room_labels():
                for entity in text_entities:
                    label = entity.dxf.text if entity.dxftype() == "TEXT" else entity.plain_text()
                    if label != "":
                        yield entity.dxf.handle, label, label_index.insertion(entity)

            for Room_poly in polygon_entities:
                try:

                    RoomPoly_ID = Room_poly.dxf.handle

                    poly_pts = [fp[0:2] for fp in Room_poly.get_points()]

                    if len(poly_pts) < 3:
                        continue

                    Room_polygon_points = Polygon(poly_pts)

                    # The index preserves DXF order and includes the boundary tolerance.
                    # Keep the exact containment check and the first matching label.
                    candidates = label_index.near(
                        "room_labels", Room_polygon_points, room_labels, lambda item: item[2]
                    )
                    for (label_id, label, point), _ in candidates:
                        if self.PolygonContainPoint(poly=Room_polygon_points, point=point):
                            RoomDict[label_id] = [label, Room_polygon_points, Room_poly]
                            break
                    else:
                        logging.warning(f'Polygon #REF ({RoomPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())

        return RoomDict

    def DoorLayerDict(self, DoorData):

        DoorDict = dict()
        try:
            polygon_entities = [Door_poly for Door_poly in DoorData if Door_poly.dxftype() == 'LWPOLYLINE' and Door_poly.closed]
            text_entities = [Door_text for Door_text in DoorData if Door_text.dxftype() in ("TEXT", "MTEXT")]

            label_index = _FFIDataIndex()

            def door_labels():
                for entity in text_entities:
                    label = entity.dxf.text if entity.dxftype() == "TEXT" else entity.plain_text()
                    if label != "":
                        yield entity.dxf.handle, label, label_index.insertion(entity)

            for Door_poly in polygon_entities:
                try:

                    DoorPoly_ID = Door_poly.dxf.handle

                    poly_pts = [fp[0:2] for fp in Door_poly.get_points()]

                    if len(poly_pts) < 3:
                        continue

                    Door_polygon_points = Polygon(poly_pts)

                    # Check nearby labels in DXF order so the first match still wins.
                    candidates = label_index.near(
                        "door_labels", Door_polygon_points, door_labels, lambda item: item[2]
                    )
                    for (label_id, label, point), _ in candidates:
                        if self.PolygonContainPoint(poly=Door_polygon_points, point=point):
                            DoorDict[label_id] = [label, Door_polygon_points, point]
                            break
                    else:
                        logging.warning(f'Polygon #REF ({DoorPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())
        return DoorDict

    def WindowLayerDict(self, WindowData):

        WindowDict = dict()
        try:
            # Renamed from DoorData to filter WindowData
            polygon_entities = [Window_poly for Window_poly in WindowData if
                                Window_poly.dxftype() == 'LWPOLYLINE' and Window_poly.closed]
            text_entities = [Window_text for Window_text in WindowData if Window_text.dxftype() in ("TEXT", "MTEXT")]

            label_index = _FFIDataIndex()
            for Window_poly in polygon_entities:
                try:

                    WindowPoly_ID = Window_poly.dxf.handle

                    poly_pts = [fp[0:2] for fp in Window_poly.get_points()]

                    if len(poly_pts) < 3:
                        continue

                    Window_polygon_points = Polygon(poly_pts)

                    WindowContainsLabel = []

                    for Window_text in label_index.texts(text_entities, Window_polygon_points):

                        Window_Label = Window_text.dxf.text if Window_text.dxftype() == 'TEXT' else Window_text.plain_text()

                        if Window_Label == "":
                            continue

                        Window_Label_ID = Window_text.dxf.handle

                        WindowLabel_point = Point([Window_text.dxf.insert[0], Window_text.dxf.insert[1]])

                        if self.PolygonContainPoint(poly=Window_polygon_points, point=WindowLabel_point):
                            WindowContainsLabel.append(
                                [Window_Label_ID, Window_Label, Window_polygon_points, WindowLabel_point])

                            break

                    if WindowContainsLabel:

                        for Window_data in WindowContainsLabel:
                            WindowDict[Window_data[0]] = Window_data[1:]
                    else:

                        logging.warning(f'Polygon #REF ({WindowPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.format_exc())  # Fixed print_exc() to format_exc() for proper logging
                    continue

        except Exception:
            logging.error(traceback.format_exc())
        return WindowDict

    def fire_wall_layer(self, queries):

        text_poly_dict = dict()
        try:
            polygon_entities=[query for query in queries if query.dxftype() == "LWPOLYLINE" and query.closed]
            text_entities=[query1 for query1 in queries if query1.dxftype() in ("TEXT", "MTEXT")]

            label_index = _FFIDataIndex()
            for query in polygon_entities:
                try:
                    if len(query.get_points("xy"))<3:
                        continue
                    polygon = Polygon(query.get_points("xy"))
                    polygon_id = query.dxf.handle
                    text = None
                    label_id = None

                    for query1 in label_index.texts(text_entities, polygon):
                        text_point = Point(query1.dxf.insert)
                        text_id = query1.dxf.handle
                        text_name = query1.dxf.text if query1.dxftype() == "TEXT" else query1.plain_text()
                        # if polygon.contains(text_point):
                        if self.PolygonContainPoint(poly=polygon,point=text_point):

                            text = text_name

                            label_id = text_id

                            break

                    if text and label_id:
                        text_poly_dict[polygon_id] = (text, polygon,label_id)

                except Exception:
                    print(traceback.print_exc())
                    continue
        except Exception:
            print(traceback.print_exc())

        return text_poly_dict

    def terraceLayer_dict(self, terrace_query):
        terrace_d = {}
        try:
            polygon_entities=[entity for entity in terrace_query if entity.dxftype() == "LWPOLYLINE" and entity.closed]
            text_entities=[text_entity for text_entity in terrace_query if text_entity.dxftype() in ("TEXT","MTEXT") ]
            label_index = _FFIDataIndex()
            for entity in polygon_entities:
                try:
                    terrace_id = entity.dxf.handle
                    terrace_p = [pp[0:2] for pp in entity.get_points()]
                    if len(terrace_p) < 3:
                        continue
                    terrace_polygon = Polygon(terrace_p)

                    for text_entity in label_index.texts(text_entities, terrace_polygon):
                        terrace_name = text_entity.dxf.text if text_entity.dxftype() == "TEXT" else text_entity.plain_text()
                        terrace_po = [text_entity.dxf.insert[0], text_entity.dxf.insert[1]]
                        terrace_point = Point(terrace_po)

                        # if terrace_polygon.contains(terrace_point):
                        if self.PolygonContainPoint(poly=terrace_polygon,point=terrace_point):
                            terrace_d[terrace_id] = (terrace_name, terrace_polygon)

                except Exception:
                    print(traceback.print_exc())
                    continue

        except Exception:
            print(traceback.print_exc())
        return terrace_d

    def staircaseLayer_d(self,staircase_query):
        staircase_d ={}
        try:
            polygon_entities=[entity for entity in staircase_query if entity.dxftype() == "LWPOLYLINE" and entity.closed]
            text_entities=[text_entity for text_entity in staircase_query if text_entity.dxftype() in ("TEXT","MTEXT")]
            label_index = _FFIDataIndex()
            for entity in polygon_entities:
                try:
                    staircase_id = entity.dxf.handle
                    staircase_p=[pp[0:2] for pp in entity.get_points()]
                    if len(staircase_p)<3:
                        continue
                    staircase_polygon =Polygon(staircase_p)
                    # print(staircase_polygon)

                    for text_entity in label_index.texts(text_entities, staircase_polygon):

                        staircase_name=text_entity.dxf.text if text_entity.dxftype() =="TEXT" else text_entity.plain_text()
                        staircase_text =staircase_name.lower()

                        if "staircase" in staircase_text and "wall" not in staircase_text and "pump" not in staircase_text:
                            staircase_po = [text_entity.dxf.insert[0], text_entity.dxf.insert[1]]
                            staircase_point=Point(staircase_po)

                            if staircase_polygon.contains(staircase_point):

                                staircase_d[staircase_id] =(staircase_name,staircase_polygon,staircase_point)

                except Exception:
                    print(traceback.print_exc())
                    continue

        except Exception:
            print(traceback.print_exc())

        return staircase_d

    def firedoorLayer_dict(self, firedoor_query):

        fire_door_d = {}

        lwpolylines = []
        fire_texts = []
        opening_polygons = []

        for entity in firedoor_query:

            dxftype = entity.dxftype()

            if dxftype == "LWPOLYLINE":
                lwpolylines.append(entity)

            elif dxftype in ("TEXT", "MTEXT"):

                text = (entity.dxf.text if dxftype == "TEXT" else entity.plain_text())

                filter_text = (text.lower().replace(" ", "").replace("\n", ""))

                if any(x in filter_text for x in ("firedoor", "exitdoor","fireexitdoor","exit")):

                    insert = entity.dxf.insert

                    fire_texts.append((entity,text,Point((insert.x, insert.y))))

            elif dxftype == "INSERT":

                block_polygons = []
                block_texts = []

                for v_entity in entity.virtual_entities():

                    v_type = v_entity.dxftype()

                    if v_type == "LWPOLYLINE" and v_entity.closed:

                        pts = [p[:2] for p in v_entity.get_points()]

                        if len(pts) < 3:

                            continue

                        poly = Polygon(pts)

                        block_polygons.append(poly)

                    elif v_type in ("TEXT", "MTEXT"):

                        txt = (v_entity.dxf.text if v_type == "TEXT" else v_entity.plain_text())

                        filter_txt = (txt.lower().replace(" ", "").replace("\n", ""))

                        if ("firedooropeninginside" in filter_txt or "firedooropeningoutside" in filter_txt):
                            insert = v_entity.dxf.insert
                            point = Point((insert.x, insert.y))

                            block_texts.append((txt, point))

                if block_polygons and block_texts:
                    # Keep each polygon paired with the labels from its own block.
                    opening_polygons.extend((poly, block_texts) for poly in block_polygons)

        opening_index = _FFIDataIndex()
        for poly_entity in lwpolylines:

            pts = [p[:2] for p in poly_entity.get_points()]

            if len(pts) < 3:
                continue

            firedoor_polygon = Polygon(pts)

            minx, miny, maxx, maxy = firedoor_polygon.bounds

            door_labels = []
            candidates = opening_index.near(
                "door_labels", firedoor_polygon, lambda: fire_texts, lambda item: item[2]
            )
            for (text_entity, firedoor_name, firedoor_point), _ in candidates:
                x, y = firedoor_point.x, firedoor_point.y

                # Fast bbox check
                if not (minx <= x <= maxx and miny <= y <= maxy):
                    continue

                if not firedoor_polygon.contains(firedoor_point):
                    continue

                door_labels.append((text_entity.dxf.handle, firedoor_name))

            if not door_labels:
                continue

            # Every label on this door uses the last matching opening in DXF order.
            last_opening = None
            candidates = opening_index.near(
                "openings", firedoor_polygon, lambda: opening_polygons, lambda item: item[0]
            )
            for (fdoor_polygon, block_texts), _ in candidates:
                if round(firedoor_polygon.distance(fdoor_polygon), 2) != 0.0:
                    continue

                for fdoor_name, fdoor_point in block_texts:
                    if fdoor_polygon.contains(fdoor_point) or round(fdoor_polygon.distance(fdoor_point), 2) == 0.0:
                        last_opening = (fdoor_name, fdoor_polygon, fdoor_point)

            if last_opening is not None:
                for firedoor_TEXTid, firedoor_name in door_labels:
                    fire_door_d[firedoor_TEXTid] = [*last_opening, firedoor_name]

        return fire_door_d

    def StairCase_pump_layer_dict(self, staircase_query):
        staircase_pump_d = {}
        label_index = _FFIDataIndex()
        labels = [e for e in staircase_query if e.dxftype() in ("TEXT", "MTEXT")]
        for entity in staircase_query:
            if entity.dxftype() == "LWPOLYLINE" and entity.closed:
                staircase_poly_id=entity.dxf.handle
                staircase_p = [pp[0:2] for pp in entity.get_points()]
                if len(staircase_p) < 3:
                    continue
                staircase_polygon = Polygon(staircase_p)


                for text_entity in label_index.texts(labels, staircase_polygon):
                    if text_entity.dxftype() in ["TEXT", "MTEXT"]:
                        staircase_pump_label_id= text_entity.dxf.handle
                        staircase_pump_name = text_entity.dxf.text if text_entity.dxftype() == "TEXT" else text_entity.plain_text()
                        staircase_text = staircase_pump_name.lower().replace(" ", "")

                        if "staircase" in staircase_text and "pump" in staircase_text:

                            staircase_po = [text_entity.dxf.insert[0], text_entity.dxf.insert[1]]
                            staircase_point = Point(staircase_po)

                            if staircase_polygon.contains(staircase_point):
                                staircase_pump_d[staircase_pump_label_id]=(staircase_pump_name,staircase_polygon,staircase_point)


        return staircase_pump_d

    def balconylayer_dict(self,balc_query):
        balcony_d={}
        try:
            polygon_entities=[entity for entity in balc_query if entity.dxftype() == "LWPOLYLINE" and entity.closed]
            text_entities=[text_entity for text_entity in balc_query if text_entity.dxftype() in ("TEXT", "MTEXT")]

            label_index = _FFIDataIndex()
            for entity in polygon_entities:
                try:
                    balcony_poly_id = entity.dxf.handle
                    balc_p = [pp[0:2] for pp in entity.get_points()]
                    if len(balc_p) < 3:
                        continue
                    balcony_polygon = Polygon(balc_p)
                    # print(staircase_polygon)

                    balcony_list=[]
                    for text_entity in label_index.texts(text_entities, balcony_polygon):
                        balcony_id = entity.dxf.handle
                        balcony_name = text_entity.dxf.text if text_entity.dxftype() == "TEXT" else text_entity.plain_text()
                        balcony_text = balcony_name.lower().replace(" ", "")
                        if balcony_text=="":
                            continue

                        if "balcony" in balcony_text :

                            balc_po = [text_entity.dxf.insert[0], text_entity.dxf.insert[1]]
                            balcony_point = Point(balc_po)

                            if balcony_polygon.contains(balcony_point):
                                balcony_list.append([balcony_id,balcony_name, balcony_polygon, balcony_point])
                                break

                    if balcony_list:
                        for balcony_data in balcony_list:
                            balcony_d[balcony_data[0]] = balcony_data[1:]

                    else:
                        logging.warning(f'Polygon #REF ({balcony_poly_id}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())

        return balcony_d

    def commbuaLayer_dict(self, commbua_query):
        commbua_d = {}
        try:
            polygon_entities=[entity for entity in commbua_query if entity.dxftype() == "LWPOLYLINE" and entity.closed]
            text_entities=[text_entity for text_entity in commbua_query if text_entity.dxftype() in ("TEXT", "MTEXT")]

            label_index = _FFIDataIndex()
            for entity in polygon_entities:
                try:
                    commbua_poly_id= entity.dxf.handle
                    commbua_p = [pp[0:2] for pp in entity.get_points()]
                    if len(commbua_p) < 3:
                        continue
                    commbua_polygon = Polygon(commbua_p)
                    # print(staircase_polygon)

                    commbua_list=[]
                    for text_entity in label_index.texts(text_entities, commbua_polygon):
                        commbua_id = entity.dxf.handle
                        commbua_name = text_entity.dxf.text if text_entity.dxftype() == "TEXT" else text_entity.plain_text()

                        if commbua_name=="":
                            continue
                        commbua_po = [text_entity.dxf.insert[0], text_entity.dxf.insert[1]]
                        commbua_point = Point(commbua_po)

                        if commbua_polygon.contains(commbua_point):
                            commbua_list.append([commbua_id,commbua_name, commbua_polygon, commbua_point])
                            break

                    if commbua_list:
                        for commbua_data in commbua_list:
                            commbua_d[commbua_data[0]] = commbua_data[1:]

                    else:
                        logging.warning(f'Polygon #REF ({commbua_poly_id}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue
        except Exception:
            logging.error(traceback.print_exc())

        # print(commbua_d)
        return commbua_d

    def resibuaLayer_dict(self,resibua_query):
        resibua_d = {}
        try:
            polygon_entities=[entity for entity in resibua_query if entity.dxftype() == "LWPOLYLINE" and entity.closed]
            text_entities=[text_entity for text_entity in resibua_query if text_entity.dxftype() in ("TEXT","MTEXT")]

            label_index = _FFIDataIndex()
            for entity in polygon_entities:
                try:
                    resibua_poly_id = entity.dxf.handle
                    resibua_p = [pp[0:2] for pp in entity.get_points()]
                    if len(resibua_p) < 3:
                        continue
                    resibua_polygon = Polygon(resibua_p)
                    # print(staircase_polygon)

                    resibua_list=[]
                    for text_entity in label_index.texts(text_entities, resibua_polygon):
                        resibua_id = entity.dxf.handle
                        resibua_name = text_entity.dxf.text if text_entity.dxftype() == "TEXT" else text_entity.plain_text()
                        if resibua_name=="":
                            continue
                        resibua_po = [text_entity.dxf.insert[0], text_entity.dxf.insert[1]]
                        resibua_point = Point(resibua_po)

                        if resibua_polygon.contains(resibua_point):
                            resibua_list.append([resibua_id,resibua_name, resibua_polygon, resibua_point])
                            break

                    if resibua_list:
                        for resibua_data in resibua_list:
                            resibua_d[resibua_data[0]] = resibua_data[1:]

                    else:
                        logging.warning(f'Polygon #REF ({resibua_poly_id}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue
        except Exception:
            logging.error(traceback.print_exc())

        return resibua_d

    def indbuaLayer_dict(self,indbua_query):
        indbua_d={}
        try:
            polygon_entities=[entity for entity in indbua_query if entity.dxftype() == "LWPOLYLINE" and entity.closed]
            text_entities=[text_entity for text_entity in indbua_query if text_entity.dxftype() in ("TEXT", "MTEXT")]

            label_index = _FFIDataIndex()
            for entity in polygon_entities:
                try:
                    indbua_poly_id= entity.dxf.handle
                    indbua_p = [pp[0:2] for pp in entity.get_points()]
                    if len(indbua_p) < 3:
                        continue
                    indbua_polygon = Polygon(indbua_p)

                    indbua_list=[]
                    for text_entity in label_index.texts(text_entities, indbua_polygon):

                        indbua_id = entity.dxf.handle
                        indbua_name = text_entity.dxf.text if text_entity.dxftype() == "TEXT" else text_entity.plain_text()
                        if indbua_name=="":
                            continue
                        indbua_po = [text_entity.dxf.insert[0], text_entity.dxf.insert[1]]
                        indbua_point = Point(indbua_po)

                        if indbua_polygon.contains(indbua_point):
                            indbua_list.append([indbua_id,indbua_name, indbua_polygon, indbua_point])
                            break

                    if indbua_list:
                        for indbua_data in indbua_list:
                            indbua_d[indbua_data[0]] = indbua_data[1:]

                    else:
                        logging.warning(f'Polygon #REF ({indbua_poly_id}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue
        except Exception:
            logging.error(traceback.print_exc())

        return indbua_d

    def speubuaLayer_dict(self,speubua_query):
        speubua_d={}
        try:
            polygon_entities=[entity for entity in speubua_query if entity.dxftype() == "LWPOLYLINE" and entity.closed]
            text_entities=[text_entity for text_entity in speubua_query if text_entity.dxftype() in ("TEXT", "MTEXT")]

            label_index = _FFIDataIndex()
            for entity in polygon_entities:
                try:
                    speubua_poly_id= entity.dxf.handle
                    speubua_p = [pp[0:2] for pp in entity.get_points()]
                    if len(speubua_p) < 3:
                        continue
                    speubua_polygon = Polygon(speubua_p)
                    # print(staircase_polygon)

                    speubua_list=[]
                    for text_entity in label_index.texts(text_entities, speubua_polygon):
                        if text_entity.dxftype() in ("TEXT", "MTEXT"):
                            speubua_id = entity.dxf.handle
                            speubua_name = text_entity.dxf.text if text_entity.dxftype() == "TEXT" else text_entity.plain_text()
                            if speubua_name=="":
                                continue

                            speubua_po = [text_entity.dxf.insert[0], text_entity.dxf.insert[1]]
                            speubua_point = Point(speubua_po)

                            if speubua_polygon.contains(speubua_point):
                                speubua_list.append([speubua_id,speubua_name, speubua_polygon, speubua_point])
                                break

                    if speubua_list:
                        for speubua_data in speubua_list:
                            speubua_d[speubua_data[0]] = speubua_data[1:]
                    else:
                        logging.warning(f'Polygon #REF ({speubua_poly_id}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue
        except Exception:
            logging.error(traceback.print_exc())

        return speubua_d

    def StairCaseLayerBlockDataDict(self, StairCase):


        StairCaseDict = dict()

        try:
            StairCaseList = []

            # Loop through all entities in the staircase layer
            for stair_entity in StairCase:

                try:
                    # Only process entities of type 'INSERT' (block references)
                    if stair_entity.dxftype() != 'INSERT':
                        continue


                    block_id_stair = stair_entity.dxf.handle


                    arc_points = []  # Stores sampled arc points
                    Line_Points = []  # Stores shapely LineStrings for each line
                    text_names = []  # Stores text or label strings found in block
                    intersection_points = []  # Stores intersection points between lines

                    # Get all entities inside the block reference (virtual entities)
                    virtual_ents = list(stair_entity.virtual_entities())

                    # Process each entity inside the block
                    for entity in virtual_ents:

                        # --- Handle ARC entities ---
                        if entity.dxftype() == 'ARC':
                            # Extract arc center, radius, and angles
                            center = Point(entity.dxf.center.x, entity.dxf.center.y)
                            radius = entity.dxf.radius
                            start_angle = entity.dxf.start_angle
                            end_angle = entity.dxf.end_angle

                            # Fix for arcs crossing 0° boundary
                            if end_angle < start_angle:
                                end_angle += 360


                            num_segments = 24
                            angle_step = (end_angle - start_angle) / num_segments
                            for i in range(num_segments + 1):
                                angle = start_angle + i * angle_step
                                x = center.x + radius * math.cos(math.radians(angle))
                                y = center.y + radius * math.sin(math.radians(angle))
                                arc_points.append((x, y))

                        # --- Handle LINE entities ---
                        elif entity.dxftype() == 'LINE':
                            start_points = (entity.dxf.start[0], entity.dxf.start[1])
                            end_points = (entity.dxf.end[0], entity.dxf.end[1])
                            # Store as shapely LineString for geometric operations
                            Line_Points.append(LineString([start_points, end_points]))

                        # --- Handle TEXT and MTEXT entities ---
                        elif entity.dxftype() in ['TEXT', 'MTEXT']:
                            text_val = entity.text if entity.dxftype() == 'TEXT' else entity.plain_text()
                            text_names.append(text_val)

                    # --- Compute intersection points between line pairs ---
                    for frist_line in range(len(Line_Points)):
                        for other_line in range(frist_line + 1, len(Line_Points)):
                            stiracse_line1 = Line_Points[frist_line]
                            stiracse_line2 = Line_Points[other_line]

                            # Skip duplicate or identical lines
                            if stiracse_line1.equals(stiracse_line2):
                                continue

                            # Check if two lines intersect or touch
                            if stiracse_line1.intersects(stiracse_line2) or stiracse_line1.touches(stiracse_line2):
                                intersect_point = stiracse_line1.intersection(stiracse_line2)

                                # Only add if intersection is a single point (not line overlap)
                                if intersect_point.geom_type == 'Point':
                                    intersection_points.append(Point(intersect_point.x, intersect_point.y))

                    # --- Construct the staircase polygon from arc points ---
                    stair_polygon = None
                    if len(arc_points) >= 3:
                        try:
                            stair_polygon = Polygon(arc_points)
                        except Exception:
                            stair_polygon = None

                    # --- Calculate the max distance between arc points and intersection points ---
                    stair_line_to_arc_max_distance = 0.0
                    if (arc_points and intersection_points):
                        for staircase_inter_point in intersection_points:
                            for staircase_arc_points in arc_points:
                                staircase_ap_point = Point(staircase_arc_points)
                                #  distance between intersection point and arc point
                                arc_distance = round(staircase_inter_point.distance(staircase_ap_point), 2)
                                if arc_distance > stair_line_to_arc_max_distance:
                                    stair_line_to_arc_max_distance = arc_distance

                    # --- Extract block text label (name of staircase) ---
                    block_text_stair = text_names[0] if text_names else "None"

                    # Use first intersection point
                    inter_point = intersection_points[0] if intersection_points else None


                    if stair_polygon and inter_point:
                        StairCaseList.append([block_id_stair,block_text_stair,stair_polygon,intersection_points[0],stair_line_to_arc_max_distance ])

                except Exception:

                    logging.error(traceback.print_exc())
                    continue


            for StairCase_data in StairCaseList:
                StairCaseDict[StairCase_data[0]] = StairCase_data[1:]

        except Exception:
            logging.error(traceback.print_exc())


        return StairCaseDict

    def FireDoorBlockLayerDict(self, FireDoor):
        FireDoorDict = dict()
        try:
            FireDoorList = []
            for fired_entity in FireDoor:

                if fired_entity.dxftype() == 'INSERT':
                    block_id_fired = fired_entity.dxf.handle

                    for entity in fired_entity.virtual_entities():
                        # Process geometry entities (ARC and LINE)
                        if entity.dxftype() == 'LWPOLYLINE' and entity.closed:
                            polygon_points_fired = []
                            Linestring = []

                            for sub_entity in entity.virtual_entities():
                                if sub_entity.dxftype() == 'ARC':
                                    center = Point(sub_entity.dxf.center.x, sub_entity.dxf.center.y)
                                    radius = sub_entity.dxf.radius
                                    start_angle = sub_entity.dxf.start_angle
                                    end_angle = sub_entity.dxf.end_angle

                                    # Create points along the arc
                                    num_segments = 12  # More segments for smoother arc
                                    angle_step = (end_angle - start_angle) / num_segments

                                    for i in range(num_segments + 1):
                                        angle = start_angle + i * angle_step
                                        x = center.x + radius * math.cos(math.radians(angle))
                                        y = center.y + radius * math.sin(math.radians(angle))
                                        polygon_points_fired.append((x, y))

                                elif sub_entity.dxftype() == 'LINE':
                                    start = (sub_entity.dxf.start.x, sub_entity.dxf.start.y)
                                    end = (sub_entity.dxf.end.x, sub_entity.dxf.end.y)

                                    # Prevent duplicate sequential points to avoid topology issues
                                    if not polygon_points_fired or polygon_points_fired[-1] != start:
                                        polygon_points_fired.append(start)
                                    if polygon_points_fired[-1] != end:
                                        polygon_points_fired.append(end)

                                    Linestring.append(LineString([start, end]))

                            # --- SAFE GEOMETRY CLEANING LOGIC ---
                            if len(polygon_points_fired) >= 3:
                                f_door_polygon = Polygon(polygon_points_fired)

                                # Clean geometry natively for older Shapely versions
                                if not f_door_polygon.is_valid:
                                    if make_valid is not None:
                                        f_door_polygon = make_valid(f_door_polygon)
                                    else:
                                        # Safe fallback: buffer(0) automatically solves overlapping edges/self-intersections
                                        f_door_polygon = f_door_polygon.buffer(0)
                            else:
                                continue  # Not enough points to make a polygon, skip
                            # -------------------------------------

                            block_txt_fired = None
                            for txt_entity in fired_entity.virtual_entities():
                                if txt_entity.dxftype() in ('TEXT', 'MTEXT'):
                                    text = txt_entity.dxf.text if txt_entity.dxftype() == 'TEXT' else txt_entity.plain_text()
                                    final_text = text.lower().replace(" ", "").replace("\n", "")
                                    if "firedooropeninginside" in final_text or "firedooropeningoutside" in final_text:
                                        block_txt_fired = text
                                        break

                            if block_txt_fired:
                                FireDoorList.append([block_id_fired, block_txt_fired, f_door_polygon, Linestring])

            if FireDoorList:
                for FireDoor_data in FireDoorList:
                    FireDoorDict[FireDoor_data[0]] = FireDoor_data[1:]

        except Exception:
            logging.error(traceback.format_exc())

        return FireDoorDict

    def blockbua_match_prop(self,block_bua,prop_dict):

        match_label=dict()
        for blkbua_id, blkbua_val in block_bua.items():

            blkbua_label=blkbua_val[1]

            blkbua_label=blkbua_label.lower().replace(" ","").replace("\n","")

            match_blk_label=False

            for prop_val in prop_dict.values():

                prop_label=prop_val[0].lower().replace(" ","").replace("\n","")

                if blkbua_label==prop_label:
                    match_blk_label=True
                    match_label[blkbua_id]=blkbua_val

            if not match_blk_label:

                logging.warning(f"Block BUA #REF({blkbua_id}) {blkbua_val[1]} Label not matching with any Building.")

        return match_label

    def label_In_polygon_dict(self, entities):
        poly_dict = {}

        try:
            # Pre-filter polygons and text entities for efficiency
            polygons = [e for e in entities if e.dxftype() == "LWPOLYLINE" and e.closed]
            texts = [e for e in entities if e.dxftype() in ("TEXT", "MTEXT")]

            label_index = _FFIDataIndex()
            for poly_entity in polygons:
                try:
                    poly_id = poly_entity.dxf.handle
                    poly_geom = Polygon(poly_entity.get_points("xy"))

                    for text_entity in label_index.texts(texts, poly_geom):
                        try:
                            insert = getattr(text_entity.dxf, 'insert', None)
                            if not insert:
                                continue

                            text_point = Point(insert[0], insert[1])

                            if self.PolygonContainPoint(poly_geom, text_point):
                                label = text_entity.dxf.text if text_entity.dxftype() == "TEXT" or text_entity.dxftype() == "MTEXT" else text_entity.plain_text()

                                text_id = text_entity.dxf.handle
                                poly_dict[poly_id] = (text_id, label, poly_geom)
                                break  # only first label per polygon
                        except Exception:

                            logging.error(traceback.format_exc())

                except Exception:

                    logging.error(traceback.format_exc())

        except Exception:

            logging.error(traceback.format_exc())

        return poly_dict

    def passage_layer(self,passage_data):
        error_passage_dict = {}
        unique_polygons = {}
        error_passage_list = []

        polygon_entities=[entity for entity in passage_data if entity.dxftype() == 'LWPOLYLINE' and entity.closed]
        text_entities=[label_entity for label_entity in passage_data if label_entity.dxftype() in ('TEXT', 'MTEXT')]

        label_index = _FFIDataIndex()

        def center_entities():
            return (e for e in passage_data
                    if e.dxftype() == 'LWPOLYLINE' and e.dxf.linetype == 'CENTER')

        def matching_centerlines(polygon):
            # A missing first vertex triggers near()'s original-order scan.
            candidates = label_index.near(
                "centers", polygon, center_entities, lambda e: Point(e[0][:2]))
            return [e for e, _ in candidates
                    if all(round(polygon.distance(Point(p)), 1) == 0.0
                           for p in e.get_points('xy'))]

        for entity in polygon_entities:
            try:
                props = entity.dxfattribs()
                if props.get('linetype') != 'CENTER':
                    polygon_id = entity.dxf.handle
                    points = [pt[0:2] for pt in entity.get_points()]

                    if len(points) > 3:
                        polygon = Polygon(points)
                        vertices = tuple(entity.get_points())

                        if vertices in unique_polygons:
                            error_passage_dict[polygon_id] = (
                                f"Passage Layer Found Duplicate Polygon Of {polygon_id}."
                            )
                            logging.warning(f"Passage Layer Found Duplicate Polygon Of {polygon_id}.")
                        else:
                            unique_polygons[vertices] = entity

                        polygon_labels = []

                        for label_entity in label_index.texts(text_entities, polygon):
                            label_props = label_entity.dxfattribs()
                            label_text = (
                                label_props.get('text') if label_entity.dxftype() == 'TEXT'
                                else label_entity.plain_text()
                            )
                            label_point = Point(label_props.get('insert'))

                            if polygon.contains(label_point) or round(
                                    polygon.distance(label_point), 1) == 0.0:

                                centerlines = matching_centerlines(polygon)

                                if len(centerlines) == 1:
                                    polygon_labels.append(
                                        [polygon_id, label_text, polygon, centerlines[0]]
                                    )
                                elif len(centerlines) == 0:
                                    logging.warning(f'Passage Polygon REF#({polygon_id}) Does Not Contain Any CenterLine')
                                    error_passage_list.append(
                                        f'Warning - Passage Polygon REF#({polygon_id}) Does Not Contain Any CenterLine'
                                    )
                                elif len(centerlines) > 1:
                                    logging.warning(f'Passage Polygon #REF({polygon_id}) Contains Multiple CenterLines')
                                    error_passage_list.append(
                                        f'Warning - Passage Polygon #REF({polygon_id}) Contains Multiple CenterLines'
                                    )
                                break  # Only one label per polygon

                        if len(polygon_labels) == 1:
                            error_passage_dict[polygon_labels[0][0]] = polygon_labels[0][1:]
                        elif len(polygon_labels) == 0:
                            logging.warning(f'Warning - Passage Polygon REF#({polygon_id}) Has No Label')
                        elif len(polygon_labels) > 1:
                            logging.warning(f'Warning - Passage Polygon REF#({polygon_id}) Has Multiple Labels')
            except Exception:
                logging.error(traceback.print_exc())
                continue
        return error_passage_dict

    def FloorInSection_dict(self,section_query):
        section_d={}
        polygon_entities=[entity for entity in section_query if entity.dxftype()=="LWPOLYLINE" and entity.closed]

        label_index = _FFIDataIndex()
        labels = [e for e in section_query if e.dxftype() in ("TEXT", "MTEXT")]
        for entity in polygon_entities:
            try:
                section_p=[pp[0:2] for pp in entity.get_points()]
                if len(section_p)<3:
                    continue
                section_polygon =Polygon(section_p)

                for text_entity in label_index.texts(labels, section_polygon):
                    if text_entity.dxftype() in ["TEXT", "MTEXT"]:
                        section_name=text_entity.dxf.text if text_entity.dxftype() =="TEXT" else text_entity.plain_text()
                        section_text = section_name.lower().replace(" ", "")
                        section_id=text_entity.dxf.handle
                        section_po = [text_entity.dxf.insert[0], text_entity.dxf.insert[1]]
                        section_point = Point(section_po)
                        if section_polygon.contains(section_point):
                            # print(section_name)
                            minx, miny, maxx, maxy = section_polygon.bounds
                            bbox = box(minx, miny, maxx, maxy)
                            sec_height_meters = round(abs(maxy - miny), 2)


                            section_d[section_id]=(section_name,section_polygon,section_point,sec_height_meters)
            except Exception:
                logging.error(traceback.print_exc())
                continue

        # print(section_d)
        return section_d

    def stair_bifurcated(self,*args):

        staircase_dict = dict()

        staircase_data=args[0]
        try:
            for label_entity in staircase_data:
                if label_entity.dxftype() in ('TEXT', 'MTEXT'):
                    label_id = label_entity.dxf.handle
                    label_props = label_entity.dxfattribs()
                    label_text = (
                        label_props.get('text') if label_entity.dxftype() == 'TEXT'
                        else label_entity.plain_text()
                    )

                    if any(keyword in label_text.lower() for keyword in ['bifurcatedwall', "bifurcated wall"]):
                        insert_point = label_props.get('insert')
                        label_point = Point([insert_point[0], insert_point[1]])

                        min_area=float('inf')
                        min_polygon=None
                        min_poly_id=None
                        for poly_entity in staircase_data:
                            if poly_entity.dxftype() == 'LWPOLYLINE' and poly_entity.closed:

                                if len(poly_entity.get_points("xy"))>=3:
                                    staircase_polygon=Polygon(poly_entity.get_points("xy"))

                                    if (staircase_polygon.contains(label_point)
                                            or round(staircase_polygon.distance(label_point), 1) == 0.0):
                                        bifurcated_poly_area=round(staircase_polygon.area,2)

                                        if min_area>bifurcated_poly_area:

                                            min_area=bifurcated_poly_area
                                            min_polygon=staircase_polygon
                                            min_poly_id=poly_entity.dxf.handle

                        if min_polygon and min_poly_id:
                            staircase_dict[label_id]=(label_text,min_poly_id,min_polygon)

        except Exception:

            logging.error(traceback.print_exc())

        return staircase_dict


    def stair_bifurcated_firedoor(self, *args):

        staircase_dict = dict()
        staircase_data = args[0]

        try:

            for label_entity in staircase_data:
                if label_entity.dxftype() in ('TEXT', 'MTEXT'):

                    label_props = label_entity.dxfattribs()

                    label_text = (label_props.get('text') if label_entity.dxftype() == 'TEXT' else label_entity.plain_text() )
                    if any(keyword in label_text.lower()for keyword in ['bifurcatedwall', 'bifurcated wall']):

                        insert_point = label_props.get('insert')
                        label_point = Point([insert_point[0], insert_point[1]] )

                        max_area = 0.0
                        max_polygon = None
                        max_poly_id = None

                        # ==========================================
                        # FIND MIN & MAX POLYGON
                        # ==========================================
                        for poly_entity in staircase_data:

                            if (poly_entity.dxftype() == 'LWPOLYLINE' and poly_entity.closed ):

                                if len(poly_entity.get_points("xy")) >= 3:

                                    staircase_polygon = Polygon(poly_entity.get_points("xy") )

                                    if (staircase_polygon.contains(label_point) or staircase_polygon.touches(label_point) or round( staircase_polygon.distance(label_point), 2 ) == 0.0 ):

                                        bifurcated_poly_area = round(staircase_polygon.area)

                                        if max_area < bifurcated_poly_area:
                                            max_area = bifurcated_poly_area
                                            max_polygon = staircase_polygon
                                            max_poly_id = poly_entity.dxf.handle

                        # ==========================================
                        # FIND MAIN STAIR LABEL INSIDE MAX POLYGON
                        # ==========================================
                        stair_label_id = None
                        stair_label_text = None

                        if max_polygon:

                            for txt_entity in staircase_data:

                                if txt_entity.dxftype() in ('TEXT', 'MTEXT'):

                                    txt_props = txt_entity.dxfattribs()

                                    txt = ( txt_props.get('text') if txt_entity.dxftype() == 'TEXT' else txt_entity.plain_text())

                                    # Skip bifurcated wall text
                                    if any(keyword in txt.lower() for keyword in ['bifurcatedwall', 'bifurcated wall']):

                                        continue

                                    txt_insert = txt_props.get('insert')

                                    if txt_insert is None:
                                        continue

                                    txt_point = Point([txt_insert[0], txt_insert[1]] )
                                    if ( max_polygon.contains(txt_point) or max_polygon.touches(txt_point) or round(  max_polygon.distance(txt_point), 2 ) == 0.0):
                                        stair_label_id = txt_entity.dxf.handle
                                        stair_label_text = txt
                                        break
                        # ==========================================
                        # STORE DATA
                        # ==========================================
                        if (max_polygon and max_poly_id ):
                            staircase_dict[stair_label_id] = (stair_label_text,max_polygon)

        except Exception:

            logging.error(traceback.format_exc())

        return staircase_dict

    def staircase_layer(self,*args):
        staircase_dict = {}
        unique_polygons = {}
        staircase_data=args[0]
        label_index = _FFIDataIndex()
        labels = [e for e in staircase_data if e.dxftype() in ("TEXT", "MTEXT")]
        for poly_entity in staircase_data:
            if poly_entity.dxftype() == 'LWPOLYLINE' and poly_entity.closed:
                polygon_id = poly_entity.dxf.handle
                points = [pt[0:2] for pt in poly_entity.get_points()]

                if len(points) > 3:
                    staircase_polygon = Polygon(points)
                    vertices = tuple(poly_entity.get_points())

                    if vertices in unique_polygons:
                        logging.warning(f"Staircase Layer Found Duplicate Polygon Of {polygon_id}.")
                    else:
                        unique_polygons[vertices] = poly_entity

                    polygon_labels = []

                    for label_entity in label_index.texts(labels, staircase_polygon):
                        if label_entity.dxftype() in ('TEXT', 'MTEXT'):
                            label_id = label_entity.dxf.handle
                            label_props = label_entity.dxfattribs()
                            label_text = (
                                label_props.get('text') if label_entity.dxftype() == 'TEXT'
                                else label_entity.plain_text()
                            )

                            if any(keyword in label_text.lower() for keyword in ['staircase', 'stair case']):
                                insert_point = label_props.get('insert')
                                label_point = Point([insert_point[0], insert_point[1]])

                                if (staircase_polygon.contains(label_point)
                                        or round(staircase_polygon.distance(label_point), 1) == 0.0):
                                    polygon_labels.append(
                                        [label_id, label_text, staircase_polygon, poly_entity]
                                    )
                                    break  # Only one label per polygon

                    if len(polygon_labels) == 1:
                        label_data = polygon_labels[0]
                        staircase_dict[label_data[0]] = label_data[1:]

                    elif len(polygon_labels) == 0:
                        logging.warning(f'Staircase Polygon REF#({polygon_id}) Has No Label')

                    elif len(polygon_labels) > 1:
                        logging.warning(f'Staircase Polygon REF#({polygon_id}) Has Multiple Labels')

        return staircase_dict

    def staircase_tfr_dict(self, staircase_query):

        staircase_d = {}

        closed_polygons = []
        staircase_texts = []
        line_entities = []

        for entity in staircase_query:

            dxftype = entity.dxftype()

            # Closed staircase polygons
            if dxftype == "LWPOLYLINE" and entity.closed:

                pts = [pp[0:2] for pp in entity.get_points()]

                if len(pts) < 3:
                    continue

                poly = Polygon(pts)
                closed_polygons.append((entity, poly))

            # Staircase texts
            elif dxftype in ("TEXT", "MTEXT"):

                text = (entity.dxf.text if dxftype == "TEXT" else entity.plain_text())

                filter_text = (text.lower().replace(" ", ""))

                if ("staircase" in filter_text and "wall" not in filter_text and "pump" not in filter_text):

                    insert = entity.dxf.insert

                    point = Point((insert.x, insert.y))

                    staircase_texts.append((entity, text, point))

            # LINE
            elif dxftype == "LINE" and entity.dxf.color != 161:

                start = entity.dxf.start
                end = entity.dxf.end

                line = LineString([(start.x, start.y),(end.x, end.y)])

                line_entities.append(("LINE", entity, line))

            # Open polyline
            elif (dxftype == "LWPOLYLINE" and not entity.closed and entity.dxf.color != 161):

                pts = [pp[0:2] for pp in entity.get_points()]

                if len(pts) < 2:
                    continue

                line = LineString(pts)

                line_entities.append(("OPEN_POLY", entity, line))

        stair_index = _FFIDataIndex()
        for poly_entity, staircase_polygon in closed_polygons:

            minx, miny, maxx, maxy = staircase_polygon.bounds

            for (text_entity, staircase_name, staircase_point), _ in stair_index.near(
                    "labels", staircase_polygon, lambda: staircase_texts, lambda row: row[2]):

                x, y = staircase_point.x, staircase_point.y

                # Fast bbox filtering
                if not (minx <= x <= maxx and miny <= y <= maxy):
                    continue

                if not staircase_polygon.contains(staircase_point):
                    continue

                staircase_id = text_entity.dxf.handle

                line_list = []
                poly_list = []

                for (ltype, line_entity, geom), _ in stair_index.near(
                        "paths", staircase_polygon, lambda: line_entities, lambda row: row[2]):

                    # Fast rejection
                    if not staircase_polygon.intersects(geom):
                        continue

                    if ltype == "LINE":

                        coords = list(geom.coords)

                        check = [round(staircase_polygon.distance(Point(p)), 1) == 0.0 for p in coords]

                        if all(check):
                            line_list.append(geom)

                    elif ltype == "OPEN_POLY":

                        coords = list(geom.coords)

                        check = [round(staircase_polygon.distance(Point(p)), 1) == 0.0 for p in coords]

                        if all(check):
                            line_list.append(geom)


                for (sub_entity, sub_poly), _ in stair_index.near(
                        "substairs", staircase_polygon, lambda: closed_polygons, lambda row: row[1]):

                    if staircase_polygon.equals(sub_poly):
                        continue

                    if staircase_polygon.contains(sub_poly):

                        coords = list(sub_poly.exterior.coords)

                        check = [round(staircase_polygon.distance(Point(p)), 1) == 0.0 for p in coords]

                        if all(check):
                            poly_list.append(sub_poly)

                mid = len(line_list) // 2

                first_half = line_list[:mid]
                second_half = line_list[mid:]

                staircase_d[staircase_id] = (
                    staircase_name,
                    staircase_polygon,
                    staircase_point,
                    (first_half, second_half),
                    poly_list,
                    line_list
                )

        return staircase_d

    def slab_inside_staircase(self, staircase_id,staircase_name,staircase_polygon):
        staircase_has_slab = False
        for void_entity in self.VoidEntities:
            if void_entity.dxftype() == "LWPOLYLINE" and void_entity.closed:
                void_data = [pp[0:2] for pp in void_entity.get_points()]
                if len(void_data) < 3:
                    continue
                void_polygon = Polygon(void_data)
                for text_entity in self.VoidEntities:
                    if text_entity.dxftype() in ["TEXT", "MTEXT"]:
                        slab_point = Point( [text_entity.dxf.insert[0], text_entity.dxf.insert[1]] )
                        if void_polygon.contains(slab_point):
                            if staircase_polygon.contains(void_polygon):
                                staircase_has_slab = True


        # If no slab polygon was found inside the staircase
        if not staircase_has_slab:

            return [staircase_id,staircase_name,staircase_polygon]

    def staircase_exc(self, staircase_query):
        staircase_d = {}

        staircase_polygons = []
        for entity in staircase_query:
            if entity.dxftype() == "LWPOLYLINE" and entity.closed:
                staircase_p = [pp[0:2] for pp in entity.get_points()]
                if len(staircase_p) < 3:
                    continue
                staircase_polygon = Polygon(staircase_p)
                staircase_polygons.append(staircase_polygon)

        for text_entity in staircase_query:
            if text_entity.dxftype() in ["TEXT", "MTEXT"]:
                staircase_name = (text_entity.dxf.text if text_entity.dxftype() == "TEXT" else text_entity.plain_text())
                staircase_text = staircase_name.lower().replace(" ", "")
                if ("staircase" in staircase_text and "wall" not in staircase_text and "pump" not in staircase_text ):
                    staircase_id = text_entity.dxf.handle
                    staircase_point = Point( [text_entity.dxf.insert[0], text_entity.dxf.insert[1]] )

                    #Find all staircase polygons that contain this text
                    containing_polygons = [ stair_poly for stair_poly in staircase_polygons if stair_poly.contains(staircase_point) ]

                    if not containing_polygons:
                        continue


                    if len(containing_polygons) > 1:
                        largest_polygon = max( containing_polygons, key=lambda polygon: polygon.area )
                    else:
                        largest_polygon = containing_polygons[0]


                    staircase_has_no_slab = self.slab_inside_staircase(staircase_id,staircase_name,largest_polygon)

                    if staircase_has_no_slab != None:
                        Stair_ID = staircase_has_no_slab[0]
                        Stair_Name = staircase_has_no_slab[1]
                        Stair_polygon = staircase_has_no_slab[2]
                        touch_count = 0
                        for line_entity in staircase_query:
                            # --- For LINE entities ---
                            if line_entity.dxftype() == "LINE" and line_entity.dxf.color != 161:
                                line_pts = [ (line_entity.dxf.start[0], line_entity.dxf.start[1]), (line_entity.dxf.end[0], line_entity.dxf.end[1]), ]
                                staircase_line = LineString(line_pts)
                                if ( Stair_polygon.contains(staircase_line) or Stair_polygon.touches(staircase_line) or round(Stair_polygon.distance(staircase_line), 2) == 0.0 ):
                                    start_point = Point(line_pts[0])
                                    end_point = Point(line_pts[-1])

                                    if Stair_polygon.touches(start_point) and Stair_polygon.touches(end_point):
                                        touch_count += 1

                            # --- For unclosed LWPOLYLINE entities ---
                            elif (line_entity.dxftype() == "LWPOLYLINE" and not line_entity.closed and line_entity.dxf.color != 161):
                                points = [pp[0:2] for pp in line_entity.get_points()]
                                staircase_polyline = LineString(points)
                                start_point = Point(points[0])
                                end_point = Point(points[-1])

                                if (Stair_polygon.contains(staircase_polyline) or Stair_polygon.touches(staircase_polyline)  or round(Stair_polygon.distance(staircase_polyline), 2) == 0.0):
                                    if Stair_polygon.touches(start_point) and Stair_polygon.touches(end_point):
                                        touch_count += 1


                        if touch_count >= 5:
                            staircase_d[Stair_ID] = [Stair_Name, Stair_polygon]

        return staircase_d

    def st_plan_set_propwork(self,*args):

        sets_of_prop = set()
        try:
            sp_dict = args[0]
            prop_dict = args[1]
            for sp_id, sp_data in sp_dict.items():
                sp_poly = sp_data[1]
                sp_label = sp_data[0]
                for prop_id, prop_data in prop_dict.items():
                    prop_poly = prop_data[1]
                    prop_label = prop_data[0]
                    if sp_poly.contains(prop_poly):
                        sets_of_prop.add((sp_id, sp_label, prop_id, prop_label, prop_poly))
        except Exception:
            logging.error(traceback.print_exc())
        return sets_of_prop

    def st_plan_set_fdway(self,*args):
        sets_of_prop = set()
        try:
            sp_dict = args[0]
            fd_dict = args[1]
            for sp_id, sp_data in sp_dict.items():
                sp_poly = sp_data[1]
                sp_label = sp_data[0]
                for fd_id, fd_data in fd_dict.items():
                    fd_poly = fd_data[1]
                    fd_label = fd_data[0]
                    if sp_poly.contains(fd_poly):
                        sets_of_prop.add((sp_id, sp_label, fd_id, fd_label, fd_poly))
        except Exception:
            logging.error(traceback.print_exc())
        return sets_of_prop

    def process_podium_height(self,*args):

        podium_height=0.0
        try:
            building_polygon = args[0]
            fis_data = args[1]
            for fis_data in fis_data.values():
                fis_name=fis_data[0].lower()
                if "podium" in fis_name:
                    if building_polygon.contains(fis_data[1]):

                        minx,miny,maxx,maxy=fis_data[1].bounds

                        podium_height+=round(maxy-miny,2)
        except Exception:
            logging.error(traceback.print_exc())

        return podium_height

    def extract_label_in_polygon(self,QueryEntities,layer_name="None"):
        """
        :param QueryEntities:
        :return {"label_id":["label_name","label_polygon"]}:
        """
        label_polyDict = dict()
        try:

            polygon_entities=[Polyentity for Polyentity in QueryEntities if Polyentity.dxftype() == 'LWPOLYLINE' and Polyentity.closed]

            text_entities=[Textentity for Textentity in QueryEntities if Textentity.dxftype() in ("TEXT","MTEXT")]

            label_index = _FFIDataIndex()
            for Polyentity in polygon_entities:

                PolygonId = Polyentity.dxf.handle

                poly_pts=[pp[0:2] for pp in Polyentity.get_points()]

                if len(poly_pts)<3:
                    continue

                PolygonPoints = Polygon(np.array(poly_pts))

                PolygonContainLabels = []

                for Textentity in label_index.texts(text_entities, PolygonPoints):

                    text_id = Textentity.dxf.handle

                    Properties = Textentity.dxfattribs()

                    label_name = Properties.get(
                        'text') if Textentity.dxftype() == 'TEXT' else Textentity.plain_text()
                    if label_name=="":
                        continue
                    pts = Properties.get('insert')

                    textPoint = Point(np.array([pts[0],pts[1]]))

                    if PolygonPoints.contains(textPoint) == True or round(PolygonPoints.distance(textPoint),
                                                                1) == 0.0:
                        PolygonContainLabels.append((text_id, label_name, PolygonPoints))

                if PolygonContainLabels:

                    for list_d in PolygonContainLabels:
                        label_polyDict[list_d[0]] = list_d[1:]

                else:

                    logging.warning(f'Missing Label For {layer_name} Layer Polygon REF# ({PolygonId}).')
        except Exception:
            logging.error(traceback.print_exc())

        return label_polyDict

    def extract_label_in_polygonForGL(self, QueryEntities, layer_name="None"):
        """
        :param QueryEntities:
        :return {"label_id":["label_name","label_polygon"]}:
        """
        label_polyDict = dict()
        try:

            polygon_entities = [Polyentity for Polyentity in QueryEntities if
                                Polyentity.dxftype() == 'LWPOLYLINE' and not Polyentity.closed]

            text_entities = [Textentity for Textentity in QueryEntities if Textentity.dxftype() in ("TEXT", "MTEXT")]

            for Polyentity in polygon_entities:

                PolygonId = Polyentity.dxf.handle
                poly_pts = (Polyentity.get_points("xy"))


                PolygonPoints = LineString(np.array(poly_pts))

                PolygonContainLabels = []

                for Textentity in text_entities:

                    text_id = Textentity.dxf.handle

                    Properties = Textentity.dxfattribs()

                    label_name = Properties.get(
                        'text') if Textentity.dxftype() == 'TEXT' else Textentity.plain_text()
                    if label_name == "":
                        continue
                    pts = Properties.get('insert')

                    textPoint = Point(np.array([pts[0], pts[1]]))

                    if PolygonPoints.touches(textPoint) == True or round(PolygonPoints.distance(textPoint),1) == 0.0:
                        PolygonContainLabels.append((text_id, label_name, PolygonPoints))

                if PolygonContainLabels:

                    for list_d in PolygonContainLabels:
                        label_polyDict[list_d[0]] = list_d[1:]

                else:

                    logging.warning(f'Missing Label For {layer_name} Layer Polygon REF# ({PolygonId}).')
        except Exception:
            logging.error(traceback.print_exc())

        return label_polyDict

    def PolygonContainPoint(self, poly, point):
        try:
            return poly.contains(point) or round(poly.distance(point), 1) == 0.0
        except Exception:
            logging.error(traceback.print_exc())

    def PolygonContainPolygon(self, poly1, poly2):
        try:
            return poly1.contains(poly2) or round(poly1.distance(poly2), 1) == 0.0
        except Exception:
            logging.error(traceback.print_exc())

    def PolygonContainLine(self, poly, line):
        try:
            return poly.contains(line) or round(poly.distance(line), 1) == 0.0
        except Exception:
            logging.error(traceback.print_exc())

    def get_label_inside_poly(self,layerEntities:list,layer_name:str="None"):

        LabelPoly= dict()
        try:
            polygons_entities=(e for e in layerEntities if e.dxftype()=="LWPOLYLINE" and e.closed)
            text_mtext_entities=(e for e in layerEntities if e.dxftype() in ("TEXT", "MTEXT"))

            for entity_poly in polygons_entities:

                Poly_ID = entity_poly.dxf.handle

                polygon_points = Polygon(entity_poly.get_points("xy"))

                ContainsLabels = set()

                for entity_text in text_mtext_entities:

                    text_Label = entity_text.dxf.text if entity_text.dxftype() == 'TEXT' else entity_text.plain_text()

                    if text_Label != '':

                        text_ID = entity_text.dxf.handle

                        text_point = Point(entity_text.dxf.insert[:2])

                        if self.PolygonContainPoint(poly=polygon_points, point=text_point):
                            ContainsLabels.add(
                                (text_ID, text_Label, polygon_points))

                            break

                if ContainsLabels is not None:

                    for data in ContainsLabels:
                        LabelPoly[data[0]] = data[1:]
                else:

                    logging.warning(f'Polygon {layer_name} Layer #REF ({Poly_ID}) Missing Label.')

        except Exception:
            logging.error(traceback.print_exc())
        return LabelPoly

    def BuildingContansFloor(self,*args):

        BuildFloorData = set()
        try:

            BuildingDict = args[0]
            FloorDict = args[1]

            floor_index = _FFIDataIndex()
            for Building_id, BuildingLabelPoly in BuildingDict.items():

                for Floor_id, FloorLabelPoly in floor_index.records(FloorDict, BuildingLabelPoly[1]):

                    # if BuildingLabelPoly[1].contains(FloorLabelPoly[1]) == True or BuildingLabelPoly[1].touches(FloorLabelPoly[1]) == True or round(BuildingLabelPoly[1].distance(FloorLabelPoly[1]),1) == 0.0:
                    if self.PolygonContainPolygon(poly1=BuildingLabelPoly[1],poly2=FloorLabelPoly[1]):

                        BuildFloorData.add((Building_id,BuildingLabelPoly[0],Floor_id,FloorLabelPoly[0],FloorLabelPoly[1],FloorLabelPoly[2]))
        except Exception:
            logging.error(traceback.print_exc())

        return BuildFloorData

    def BuildingLayerDict(self, BuildingData):

        BuildingDict = dict()
        try:
            polygon_entities=[building_poly for building_poly in BuildingData if building_poly.dxftype() == 'LWPOLYLINE' and building_poly.closed]
            text_entities=[building_text for building_text in BuildingData if building_text.dxftype() in ("TEXT","MTEXT")]

            label_index = _FFIDataIndex()
            for building_poly in polygon_entities:

                BuildingPoly_ID = building_poly.dxf.handle

                poly_pts=[bp[0:2] for bp in building_poly.get_points()]

                if len(poly_pts)<3:
                    continue
                Building_polygon_points = Polygon(poly_pts)

                BuildingContainsLabel = []

                for building_text in label_index.texts(text_entities, Building_polygon_points):

                    Building_Label = building_text.dxf.text if building_text.dxftype() == 'TEXT' else building_text.plain_text()

                    if Building_Label == '':
                        continue

                    Building_Label_ID = building_text.dxf.handle

                    BuildingLabel_point = Point([building_text.dxf.insert[0], building_text.dxf.insert[1]])

                    if self.PolygonContainPoint(poly=Building_polygon_points,point=BuildingLabel_point):

                        BuildingContainsLabel.append([Building_Label_ID, Building_Label, Building_polygon_points])

                        break

                if BuildingContainsLabel:

                    for Building_data in BuildingContainsLabel:

                        BuildingDict[Building_data[0]] = Building_data[1:]
                else:

                    logging.warning(f'Polygon #REF ({BuildingPoly_ID}) Missing Label')
        except:
            logging.error(traceback.print_exc())

        return BuildingDict

    def FloorLayerDict(self, FloorData):

        FloorDict = dict()
        try:
            polygon_entities=[Floor_poly for Floor_poly in FloorData if Floor_poly.dxftype() == 'LWPOLYLINE' and Floor_poly.closed]
            text_entities=[Floor_text for Floor_text in FloorData if Floor_text.dxftype() in ("TEXT","MTEXT")]

            label_index = _FFIDataIndex()
            for Floor_poly in polygon_entities:
                try:

                    FloorPoly_ID = Floor_poly.dxf.handle

                    poly_pts=[fp[0:2] for fp in Floor_poly.get_points()]

                    if len(poly_pts)<3:
                        continue

                    Floor_polygon_points = Polygon(poly_pts)

                    FloorContainsLabel = []

                    for Floor_text in label_index.texts(text_entities, Floor_polygon_points):

                        Floor_Label = Floor_text.dxf.text if Floor_text.dxftype() == 'TEXT' else Floor_text.plain_text()

                        if Floor_Label=="":
                            continue

                        Floor_Label_ID = Floor_text.dxf.handle

                        FloorLabel_point = Point([Floor_text.dxf.insert[0], Floor_text.dxf.insert[1]])

                        if self.PolygonContainPoint(poly=Floor_polygon_points,point=FloorLabel_point):

                            FloorContainsLabel.append([Floor_Label_ID, Floor_Label, Floor_polygon_points,FloorPoly_ID])

                            break

                    if FloorContainsLabel:

                        for Floor_data in FloorContainsLabel:

                            FloorDict[Floor_data[0]] = Floor_data[1:]
                    else:

                        logging.warning(f'Polygon #REF ({FloorPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())
        return FloorDict

    def FloorContainsData(self,*args):
        roomList = []
        try:
            Floorpoly = args[0]
            RoomDictData = args[1]
            ParkingDictData = args[2]
            for room_id, roomlebel_poly in RoomDictData.items():

                # if Floorpoly.contains(roomlebel_poly[2]) or round(Floorpoly.distance(roomlebel_poly[2]), 1) == 0.0:
                if self.PolygonContainPolygon(poly1=Floorpoly,poly2=roomlebel_poly[2]):
                    roomList.append([room_id,roomlebel_poly[0],roomlebel_poly[1],roomlebel_poly[2]])

            for park_id,parklabel_poly in ParkingDictData.items():

                # if Floorpoly.contains(parklabel_poly[0]) == True or round(Floorpoly.distance(parklabel_poly[0]),1)==0.0:
                if self.PolygonContainPolygon(poly1=Floorpoly, poly2=parklabel_poly[0]):
                    roomList.append([park_id ,parklabel_poly[2],parklabel_poly[1],parklabel_poly[0]])
        except Exception:
            logging.error(traceback.print_exc())

        return roomList

    def List_OF_layers_Data(self, group_of_layers_entities):

        RoomDict = dict()

        # Process polygons
        try:
            # Separate out text entities into a dictionary for quick access

            text_entities = {
                entity.dxf.handle: (entity, entity.dxf.text if entity.dxftype() == "TEXT" else entity.plain_text()) for
                entity in group_of_layers_entities if entity.dxftype() in ["MTEXT", "TEXT"]}

            label_index = _FFIDataIndex()
            for entity_poly in group_of_layers_entities:

                if entity_poly.dxftype() == "LWPOLYLINE" and entity_poly.closed:

                    Poly_Id = entity_poly.dxf.handle
                    if len(entity_poly.get_points())>=3:
                        Rooms_poly_pts = Polygon([rp[0:2] for rp in entity_poly.get_points()])

                        # Check for labels in the previously collected text entities

                        Room_list = []

                        for (Rooms_text_ID, (entity_text, Room_Label)), _ in label_index.near(
                                "labels", Rooms_poly_pts, text_entities.items, lambda row: label_index.insertion(row[1][0])):

                            if Room_Label.strip()!='':

                                RomLabel_pts = Point([entity_text.dxf.insert[0], entity_text.dxf.insert[1]])

                                # Check if the point is inside the polygon

                                if self.PolygonContainPoint(poly=Rooms_poly_pts, point=RomLabel_pts):

                                    Room_list.append([Rooms_text_ID, entity_text, Room_Label, Rooms_poly_pts])

                        if Room_list:

                            for Rooms_data in Room_list:

                                RoomDict[Rooms_data[0]] = Rooms_data[1:]

                        else:

                            logging.warning(f'Polygon #REF ({Poly_Id}) Missing Label')
        except Exception:
            logging.error(traceback.print_exc())

        return RoomDict

    def staircase_inside_resi_comm_ind_sep_terr_Bua(self, resibuaLayer):

        RoomDict = dict()

        # Process polygons
        try:
            # Separate out text entities into a dictionary for quick access

            text_entities = {
                entity.dxf.handle: (entity, entity.dxf.text if entity.dxftype() == "TEXT" else entity.plain_text()) for
                entity in resibuaLayer if entity.dxftype() in ["MTEXT", "TEXT"]}

            label_index = _FFIDataIndex()
            for entity_poly in resibuaLayer:

                if entity_poly.dxftype() == "LWPOLYLINE" and entity_poly.closed:

                    Poly_Id = entity_poly.dxf.handle
                    if len(entity_poly.get_points())>=3:
                        Rooms_poly_pts = Polygon([rp[0:2] for rp in entity_poly.get_points()])

                        # Check for labels in the previously collected text entities

                        Room_list = []

                        for (Rooms_text_ID, (entity_text, Room_Label)), _ in label_index.near(
                                "labels", Rooms_poly_pts, text_entities.items, lambda row: label_index.insertion(row[1][0])):

                            if Room_Label.strip()!='':

                                RomLabel_pts = Point([entity_text.dxf.insert[0], entity_text.dxf.insert[1]])

                                # Check if the point is inside the polygon

                                if self.PolygonContainPoint(poly=Rooms_poly_pts, point=RomLabel_pts):

                                    Room_list.append([Rooms_text_ID, entity_text, Room_Label, Rooms_poly_pts])

                        if Room_list:

                            for Rooms_data in Room_list:

                                RoomDict[Rooms_data[0]] = Rooms_data[1:]

                        else:

                            logging.warning(f'Polygon #REF ({Poly_Id}) Missing Label')
        except Exception:
            logging.error(traceback.print_exc())

        return RoomDict

    def staircase_inside_podium_parking(self, podiumLayer):

        RoomDict = dict()

        # Process polygons
        try:
            # Separate out text entities into a dictionary for quick access

            text_entities = {
                entity.dxf.handle: (entity, entity.dxf.text if entity.dxftype() == "TEXT" else entity.plain_text()) for
                entity in podiumLayer if entity.dxftype() in ["MTEXT", "TEXT"]}

            label_index = _FFIDataIndex()
            for entity_poly in podiumLayer:

                if entity_poly.dxftype() == "LWPOLYLINE" and entity_poly.closed:

                    Poly_Id = entity_poly.dxf.handle
                    if len(entity_poly.get_points())>=3:
                        Rooms_poly_pts = Polygon([rp[0:2] for rp in entity_poly.get_points()])

                        # Check for labels in the previously collected text entities

                        Room_list = []

                        for (Rooms_text_ID, (entity_text, Room_Label)), _ in label_index.near(
                                "labels", Rooms_poly_pts, text_entities.items, lambda row: label_index.insertion(row[1][0])):

                            if Room_Label.strip()!='':

                                RomLabel_pts = Point([entity_text.dxf.insert[0], entity_text.dxf.insert[1]])

                                # Check if the point is inside the polygon

                                if self.PolygonContainPoint(poly=Rooms_poly_pts, point=RomLabel_pts):

                                    Room_list.append([Rooms_text_ID, entity_text, Room_Label, Rooms_poly_pts])

                        if Room_list:

                            for Rooms_data in Room_list:

                                RoomDict[Rooms_data[0]] = Rooms_data[1:]

                        else:

                            logging.warning(f'Polygon #REF ({Poly_Id}) Missing Label')
        except Exception:
            logging.error(traceback.print_exc())

        return RoomDict

    # def FFIOverlapping_Blk_to_Blk(self,*args):
    #
    #     Errorlist = []
    #     try:
    #         Insert_block = args[0]
    #         firefittingInstallation = args[1]
    #         OverlappingEntities = set()
    #
    #         insert_blocks_info = [
    #             (Point(entity1.dxf.insert[0], entity1.dxf.insert[1]), entity1.dxf.handle, entity1.dxf.name.replace(' ', ''))
    #             for entity1 in Insert_block
    #         ]
    #
    #         firefitting_info = [
    #             (Point(entity2.dxf.insert[0], entity2.dxf.insert[1]), entity2.dxf.handle, entity2.dxf.name.replace(' ', ''))
    #             for entity2 in firefittingInstallation if entity2.dxftype() == 'INSERT'
    #         ]
    #
    #         Errorlist.extend(
    #             f"{In_block_Name} #REF ({In_block_id}) Overlapping On {block_name} #REF ({block_id})"
    #             for entity1_point, In_block_id, In_block_Name in insert_blocks_info
    #             for block_point, block_id, block_name in firefitting_info
    #             if (block_id != In_block_id) and
    #             ((block_id, In_block_id) not in OverlappingEntities) and
    #             ((In_block_id, block_id) not in OverlappingEntities) and
    #             OverlappingEntities.add((block_id, In_block_id)) is None and
    #             block_point.distance(entity1_point) == 0.0
    #         )
    #     except Exception:
    #         print(traceback.print_exc())
    #
    #     return Errorlist

    def _firefighting_dicts(self, entities, *, general=True, compartment=True, block_texts=None):
        """Read each INSERT once, keeping the last applicable label in each dictionary."""
        all_labels = {}
        compartment_labels = {}
        reader = _BlockTextReader()
        try:
            for entity in entities:
                kind = entity.dxftype()
                is_block = kind == "INSERT"
                if is_block:
                    children = reader.labels(entity, attributes=True)
                    labels = []
                elif general and kind in ("TEXT", "MTEXT"):
                    children = reader._values((entity,), attributes=True)
                else:
                    continue

                for name, insert in children:
                    handle = entity.dxf.handle
                    if is_block and block_texts is not None:
                        labels.append(name)
                    matches = False
                    if compartment and is_block:
                        label = name.lower().replace(" ", "")
                        matches = ("freshair" in label or "jet" in label
                                   or "exhaust" in label or "manhole" in label)

                    if general or matches:
                        entry = (name, Point(insert[0], insert[1]))
                        if general:
                            all_labels[handle] = entry
                        if matches:
                            # Later nonmatching labels must not erase a previous match.
                            compartment_labels[handle] = entry

                if is_block and block_texts is not None:
                    block_texts[id(entity)] = labels

        except Exception:
            if block_texts is not None:
                block_texts.clear()
            if general and compartment:
                # Replay the DXF query separately on bad data. Each original pass
                # can stop at a different record and return its own partial result.
                return self.firefightingdict(entities), self.firefightingdict_compart(entities)
            logging.error(traceback.print_exc())

        return all_labels, compartment_labels

    def firefightingdict(self, FireFightingEntities):
        return self._firefighting_dicts(FireFightingEntities, compartment=False)[0]

    def firefightingdict_compart(self, FireFightingEntities):
        return self._firefighting_dicts(FireFightingEntities, general=False)[1]

    def LiftLayerDict(self, LiftData):

        LiftDict = dict()
        try:

            polygon_entities=[Lift_poly for Lift_poly in LiftData if Lift_poly.dxftype()=="LWPOLYLINE" and Lift_poly.closed]
            text_entities=[Lift_text for Lift_text in LiftData if Lift_text.dxftype() in ('TEXT','MTEXT')]

            label_index = _FFIDataIndex()

            def lift_labels():
                for entity in text_entities:
                    label = entity.dxf.text if entity.dxftype() == "TEXT" else entity.plain_text()
                    if label != "":
                        yield entity.dxf.handle, label, label_index.insertion(entity)

            for Lift_poly in polygon_entities:

                try:

                    LiftPoly_ID = Lift_poly.dxf.handle

                    poly_pts=[lp[0:2] for lp in Lift_poly.get_points()]

                    if len(poly_pts)<3:
                        continue

                    Lift_polygon_points = Polygon(poly_pts)

                    LiftContainsLabel = []

                    # Keep all matching labels in drawing order, including near-boundary points.
                    candidates = label_index.near(
                        "lift_labels", Lift_polygon_points, lift_labels, lambda item: item[2]
                    )
                    for (Lift_Label_ID, Lift_Label, LiftLabel_point), _ in candidates:
                        if self.PolygonContainPoint(poly=Lift_polygon_points,point=LiftLabel_point):

                            LiftContainsLabel.append([Lift_Label_ID, Lift_Label, Lift_polygon_points,Lift_poly])

                    if LiftContainsLabel:

                        for Lift_data in LiftContainsLabel:

                            LiftDict[Lift_data[0]] = Lift_data[1:]

                    else:

                        logging.warning(f'Polygon #REF ({LiftPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())
        return LiftDict

    def LiftDoorLayerDict(self, LiftDoorData):

        LiftDoorDict = {}
        try:
            for lift_entity in LiftDoorData:

                if lift_entity.dxftype() == "INSERT":
                    insert_handle = lift_entity.dxf.handle

                    lift_polygon = None
                    labels_inside = []

                    # ---- Extract virtual entities ----
                    for lify_poly in lift_entity.virtual_entities():


                        # CASE 1: Closed polygon
                        if lify_poly.dxftype() == "LWPOLYLINE" and lify_poly.closed:

                            poly_pts = [pt[0:2] for pt in lify_poly.get_points()]
                            if len(poly_pts) >= 3:
                                lift_polygon = Polygon(poly_pts)


                        # CASE 2: Text / MText
                        elif lify_poly.dxftype() in ("TEXT", "MTEXT"):

                            text_value = lify_poly.dxf.text if lify_poly.dxftype() == "TEXT" else lify_poly.plain_text()
                            if text_value.strip() == "":
                                continue
                            text_point = Point(lify_poly.dxf.insert[0], lify_poly.dxf.insert[1])

                            labels_inside.append([text_value, text_point])




                    if lift_polygon is None:
                        continue

                    for text_data in labels_inside:
                        label_text, text_point = text_data

                        if self.PolygonContainPoint(poly=lift_polygon, point=text_point):
                            LiftDoorDict[insert_handle] = [label_text, lift_polygon]
                        else:
                            logging.warning(f'Lift Polygon #REF ({insert_handle}) Missing Label')




        except Exception:
            logging.error(traceback.print_exc())

        return LiftDoorDict

    def find_min_length(self,*args):
        min_length = float('inf')

        for line in args[0]:
            length = round(line.length, 2)

            if length < min_length:
                min_length = length

        return round(min_length, 2) if min_length != float('inf') else 0.0


    def StairCaseLayerDict(self, staircase_query):

        StairCaseDict = {}

        try:

            closed_polylines = []
            texts = []
            line_entities = []
            open_polylines = []
            insert_data = []

            for entity in staircase_query:

                dxftype = entity.dxftype()

                if dxftype in ["TEXT", "MTEXT"]:
                    texts.append(entity)

                elif dxftype == "LINE" and entity.dxf.color != 161:
                    line_entities.append(entity)

                elif dxftype == "LWPOLYLINE":
                    if entity.closed:
                        closed_polylines.append(entity)

                    elif entity.dxf.color != 161:
                        open_polylines.append(entity)
                elif dxftype == "INSERT":
                    insert_data.append(entity)

            stair_index = _FFIDataIndex()

            def staircase_labels():
                for entity in texts:
                    name = entity.dxf.text if entity.dxftype() == "TEXT" else entity.plain_text()
                    label = name.lower().replace(" ", "")
                    if "staircase" not in label or "wall" in label or "pump" in label:
                        continue
                    yield entity, name, stair_index.insertion(entity)

            def path_vertices():
                for entity in line_entities:
                    start, end = entity.dxf.start, entity.dxf.end
                    yield [(start[0], start[1]), (end[0], end[1])]
                for entity in open_polylines:
                    pts = [p[:2] for p in entity.get_points()]
                    if len(pts) >= 2:
                        yield pts

            def measure_staircase(polygon):
                # A path can qualify only if its first vertex is close enough.
                # Still check every vertex with the original one-decimal tolerance.
                paths = stair_index.near(
                    "paths", polygon, path_vertices, lambda pts: Point(pts[0])
                )
                line_list = []
                for pts, _ in paths:
                    if all(round(polygon.distance(Point(pt)), 1) == 0.0 for pt in pts):
                        line_list.append(LineString(pts))

                landing_zone_count = 0
                blocks = stair_index.near(
                    "blocks", polygon, lambda: insert_data, stair_index.insertion
                )
                for block, point in blocks:
                    if point is None:
                        point = stair_index.insertion(block)
                    if not polygon.contains(point):
                        continue
                    for entity in block.virtual_entities():
                        if entity.dxftype() in ("TEXT", "MTEXT"):
                            text_val = entity.text if entity.dxftype() == "TEXT" else entity.plain_text()
                            if "landingclearancezone" in text_val.lower().replace(" ", "").replace("\n", ""):
                                landing_zone_count += 1

                return self.find_min_length(line_list), landing_zone_count

            for poly_entity in closed_polylines:

                staircase_p = [p[:2] for p in poly_entity.get_points()]

                if len(staircase_p) < 3:
                    continue

                staircase_polygon = Polygon(staircase_p)

                minx, miny, maxx, maxy = staircase_polygon.bounds

                measurements = None
                candidates = stair_index.near(
                    "labels", staircase_polygon, staircase_labels, lambda item: item[2]
                )
                for (text_entity, staircase_name, staircase_point), _ in candidates:
                    x = staircase_point.x
                    y = staircase_point.y

                    if not (minx <= x <= maxx and miny <= y <= maxy):
                        continue

                    if not staircase_polygon.contains(staircase_point):
                        continue

                    staircase_id = text_entity.dxf.handle
                    if measurements is None:
                        measurements = measure_staircase(staircase_polygon)
                    StairCaseDict[staircase_id] = (staircase_name, staircase_polygon, *measurements)

        except Exception:

            logging.error(traceback.format_exc())

        return StairCaseDict

    def StairCaseLayerDict_PUMP(self, staircase_query):
        StairCaseDict = {}
        try:
            label_index = _FFIDataIndex()
            labels = [e for e in staircase_query if e.dxftype() in ("TEXT", "MTEXT")]
            for entity in staircase_query:
                if entity.dxftype() == "LWPOLYLINE" and entity.closed:

                    staircase_p = [pp[0:2] for pp in entity.get_points()]
                    if len(staircase_p) < 3:
                        continue
                    staircase_polygon = Polygon(staircase_p)
                    # print(staircase_polygon)

                    for text_entity in label_index.texts(labels, staircase_polygon):
                        if text_entity.dxftype() in ["TEXT", "MTEXT"]:
                            staircase_name = text_entity.dxf.text if text_entity.dxftype() == "TEXT" else text_entity.plain_text()
                            staircase_text = staircase_name.lower().replace(" ", "")
                            if "staircase" in staircase_text  and "pump"  in staircase_text:

                                staircase_po = [text_entity.dxf.insert[0], text_entity.dxf.insert[1]]
                                staircase_point = Point(staircase_po)

                                if staircase_polygon.contains(staircase_point):
                                    # print(staircase_name)
                                    staircase_id = text_entity.dxf.handle
                                    StairCaseDict[staircase_id] = (staircase_name, staircase_polygon)
        except Exception:
            logging.error(traceback.print_exc())

        return StairCaseDict

    def FireTowerLayerDict(self, FireTowerData):

        FireTowerDict = dict()
        try:
            polygon_entities=[FireTower_poly for FireTower_poly in FireTowerData if FireTower_poly.dxftype() == 'LWPOLYLINE' and FireTower_poly.closed ]
            text_entities=[FireTower_text for FireTower_text in FireTowerData if FireTower_text.dxftype() in ("TEXT","MTEXT")]

            label_index = _FFIDataIndex()
            for FireTower_poly in polygon_entities:

                try:
                    FireTowerPoly_ID = FireTower_poly.dxf.handle

                    poly_pts=[fp[0:2] for fp in FireTower_poly.get_points()]

                    if len(poly_pts)<3:
                        continue

                    FireTower_polygon_points = Polygon(poly_pts)

                    FireTowerContainsLabel = []

                    for FireTower_text in label_index.texts(text_entities, FireTower_polygon_points):

                        FireTower_Label = FireTower_text.dxf.text if FireTower_text.dxftype() == 'TEXT' else FireTower_text.plain_text()

                        if FireTower_Label=="":
                            continue

                        FireTower_Label_ID = FireTower_text.dxf.handle

                        FireTowerLabel_point = Point([FireTower_text.dxf.insert[0], FireTower_text.dxf.insert[1]])

                        if self.PolygonContainPoint(poly=FireTower_polygon_points,point=FireTowerLabel_point):

                            FireTowerContainsLabel.append([FireTower_Label_ID, FireTower_Label,FireTower_polygon_points])

                    if FireTowerContainsLabel:

                        for FireTower_data in FireTowerContainsLabel:

                            FireTowerDict[FireTower_data[0]] = FireTower_data[1:]
                    else:

                        logging.warning(f'Polygon #REF ({FireTowerPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())
        return FireTowerDict

    def FireCommandLayerDict(self, FireCommandData):

        FireCommandDict = dict()
        try:
            polygon_entities=[FireCommand_poly for FireCommand_poly in FireCommandData if FireCommand_poly.dxftype() == 'LWPOLYLINE' and FireCommand_poly.closed]
            text_entities=[FireCommand_text for FireCommand_text in FireCommandData if FireCommand_text.dxftype() in ("TEXT","MTEXT")]

            label_index = _FFIDataIndex()
            for FireCommand_poly in polygon_entities:
                try:
                    FireCommandPoly_ID = FireCommand_poly.dxf.handle

                    poly_pts=[fp[0:2] for fp in FireCommand_poly.get_points()]

                    if len(poly_pts)<3:
                        continue

                    FireCommand_polygon_points = Polygon(poly_pts)

                    FireCommandContainsLabel = []

                    for FireCommand_text in label_index.texts(text_entities, FireCommand_polygon_points):

                        FireCommand_Label = FireCommand_text.dxf.text if FireCommand_text.dxftype() == 'TEXT' else FireCommand_text.plain_text()

                        if FireCommand_Label=="":
                            continue

                        FireCommand_Label_ID = FireCommand_text.dxf.handle

                        FireCommandLabel_point = Point(
                            [FireCommand_text.dxf.insert[0], FireCommand_text.dxf.insert[1]])

                        if self.PolygonContainPoint(poly=FireCommand_polygon_points,point=FireCommandLabel_point):

                            FireCommandContainsLabel.append([FireCommand_Label_ID, FireCommand_Label, FireCommand_polygon_points])

                        if FireCommandContainsLabel:

                            for FireCommand_data in FireCommandContainsLabel:

                                FireCommandDict[FireCommand_data[0]] = FireCommand_data[1:]
                        else:

                            logging.warning(f'Polygon #REF ({FireCommandPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())
        return FireCommandDict

    def FireShaftLayerDict(self, Fire_Shaft):

        FireShaftict = dict()
        try:
            polygon_entities=[FireShaftpoly for FireShaftpoly in Fire_Shaft if FireShaftpoly.dxftype() == 'LWPOLYLINE' and FireShaftpoly.closed]

            text_entities=[FireShafttext  for FireShafttext in Fire_Shaft if FireShafttext.dxftype() in ("TEXT","MTEXT")]

            label_index = _FFIDataIndex()
            for FireShaftpoly in polygon_entities:

                try:
                    FireShaftPoly_ID = FireShaftpoly.dxf.handle

                    poly_pts=[fp[0:2] for fp in FireShaftpoly.get_points()]

                    if len(poly_pts)<3:
                        continue

                    FireShaftpolygon_points = Polygon(poly_pts)

                    FireShaftontainsLabel = []

                    for FireShafttext in label_index.texts(text_entities, FireShaftpolygon_points):

                        FireShaftLabel1  = FireShafttext.dxf.text if FireShafttext.dxftype() == 'TEXT' else FireShafttext.plain_text()
                        FireShaftLabel = FireShaftLabel1.replace('\n', ' ')

                        if FireShaftLabel=="":
                            continue

                        FireShaftLabel_ID = FireShafttext.dxf.handle

                        FireShaftabel_point = Point([FireShafttext.dxf.insert[0], FireShafttext.dxf.insert[1]])

                        if self.PolygonContainPoint(poly=FireShaftpolygon_points,point=FireShaftabel_point):

                            FireShaftontainsLabel.append([FireShaftLabel_ID, FireShaftLabel, FireShaftpolygon_points])

                    if FireShaftontainsLabel:

                        for FireShaftdata in FireShaftontainsLabel:

                            FireShaftict[FireShaftdata[0]] = FireShaftdata[1:]
                    else:

                        logging.warning(f'Polygon #REF ({FireShaftPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())

        return FireShaftict

    def CompartmentationLayerDict(self, CompartmentationData):

        CompartmentationDict = dict()
        try:
            polygon_entities=[Compartmentation_poly for Compartmentation_poly in CompartmentationData if Compartmentation_poly.dxftype() == 'LWPOLYLINE' and Compartmentation_poly.closed]
            text_entities=[Compartmentation_text  for Compartmentation_text in CompartmentationData if Compartmentation_text.dxftype() in  ('TEXT','MTEXT')]

            label_index = _FFIDataIndex()
            for Compartmentation_poly in polygon_entities:
                try:
                    polygon_text_count = defaultdict(int)

                    FloorPoly_ID = Compartmentation_poly.dxf.handle

                    poly_pts=[cp[0:2] for cp in Compartmentation_poly.get_points()]

                    if len(poly_pts)<3:
                        continue
                    Compartmentation_polygon_points = Polygon(poly_pts)

                    CompartmentationContainsLabel = []

                    for Compartmentation_text in label_index.texts(text_entities, Compartmentation_polygon_points):

                        Compartmentation_Label1 = Compartmentation_text.dxf.text if Compartmentation_text.dxftype() == 'TEXT' else Compartmentation_text.plain_text()

                        Compartmentation_Label = Compartmentation_Label1.lower().replace(' ', '')

                        if Compartmentation_Label=="":
                            continue

                        if "compartmentation" in Compartmentation_Label:

                            Compartmentation_Label_ID = Compartmentation_text.dxf.handle

                            CompartmentationLabel_point = Point([Compartmentation_text.dxf.insert[0], Compartmentation_text.dxf.insert[1]])

                            if self.PolygonContainPoint(poly=Compartmentation_polygon_points,point=CompartmentationLabel_point):

                                polygon_text_count[FloorPoly_ID] += 1

                                if polygon_text_count[FloorPoly_ID] <= 1:

                                    CompartmentationContainsLabel.append([Compartmentation_Label_ID, Compartmentation_Label1,Compartmentation_polygon_points])

                    if CompartmentationContainsLabel != [] and CompartmentationContainsLabel is not None:

                        for Compartmentation_data in CompartmentationContainsLabel:

                            CompartmentationDict[Compartmentation_data[0]] = Compartmentation_data[1:]
                    else:

                        logging.warning(f'Polygon #REF ({FloorPoly_ID}) Missing Label')

                except Exception:

                    logging.error(traceback.print_exc())

                    continue
        except Exception:

            logging.error(traceback.print_exc())

        return CompartmentationDict

    @staticmethod
    def _ffi_site_label(block, cache):
        # Translation changes the insertion point, not the text. Keep different
        # scales, rotations and extrusion directions separate for virtual MTEXT.
        key = None
        if type(block) is ezdxf.entities.Insert and block.doc is not None:
            dxf = block.dxf
            key = (id(block.doc), dxf.name, dxf.xscale, dxf.yscale, dxf.zscale,
                   dxf.rotation, tuple(dxf.extrusion))
            if key in cache:
                return cache[key]

        label = None
        for child in block.virtual_entities():
            kind = child.dxftype()
            if kind in ("TEXT", "MTEXT"):
                label = child.dxf.text if kind == "TEXT" else child.plain_text()
        # The final text wins, even when it is empty and triggers the fallback.
        if key is not None:
            cache[key] = label
        return label

    def _ffi_layer_dict(self, entities, mode, index=None, polygon_matches=None):
        if index is None:
            index = _FFIDataIndex()
        if polygon_matches is None:
            polygon_matches = {}
        result = {}
        site_labels = {}

        def labels():
            for entity in entities:
                kind = entity.dxftype()
                if kind in ("TEXT", "MTEXT"):
                    text = entity.dxf.text if kind == "TEXT" else entity.plain_text()
                    yield entity.dxf.handle, text, index.insertion(entity)

        try:
            for entity in entities:
                try:
                    kind = entity.dxftype()
                    if kind == "INSERT" and mode != "closed":
                        point = index.insertion(entity)
                        name = entity.dxf.name
                        handle = entity.dxf.handle
                        if mode == "site":
                            name = self._ffi_site_label(entity, site_labels) or name
                        result[handle] = [name, point]

                    elif kind == "LWPOLYLINE":
                        handle = entity.dxf.handle
                        if not entity.closed:
                            logging.warning(f'Polygon #REF {handle} Does Not Closed Properly')
                            continue

                        # Handles can be absent or duplicated. Keep the entity
                        # with each completed search so its identity stays valid.
                        key = id(entity)
                        cached = polygon_matches.get(key)
                        if cached is None:
                            points = [lp[0:2] for lp in entity.get_points()]
                            if mode != "closed" and len(points) < 3:
                                continue
                            polygon = Polygon(points)
                            nearby = index.near("ffi_labels", polygon, labels, lambda item: item[2])
                            matches = [(label_id, text) for (label_id, text, point), _ in nearby
                                       if self.PolygonContainPoint(poly=polygon, point=point)]
                            if len(points) >= 3:
                                polygon_matches[key] = entity, polygon, matches
                        else:
                            _, polygon, matches = cached

                        if not matches:
                            logging.warning(f'Polygon #REF ({handle}) Missing Label')
                        for label_id, text in matches:
                            # Preserve separate mutable lists and source order
                            # when overlapping polygons overwrite the same label.
                            value = [text, polygon]
                            if mode == "closed":
                                value.append(handle)
                            result[label_id] = value
                except Exception:
                    logging.error(traceback.print_exc())
                    continue
        except Exception:
            logging.error(traceback.print_exc())
        return result

    def FFILayerDict1(self, FireFigthingingData):
        return self._ffi_layer_dict(FireFigthingingData, "closed")

    def FFILayerDict(self, FireFigthingingData):
        return self._ffi_layer_dict(FireFigthingingData, "general")

    def FFILayerSitePlanDict(self, FireFigthingingData):
        return self._ffi_layer_dict(FireFigthingingData, "site")

    def _ffi_layer_dicts(self, entities):
        # Each pass keeps its own insertion order, diagnostics and error handling.
        # The spatial index and the completed polygon searches live for this call.
        index = _FFIDataIndex()
        polygon_matches = {}
        logging.info(f"Processing FireFigthingingInstallation ...")
        step49_start = time.perf_counter()
        FireFigthingingInstallationDict = self._ffi_layer_dict(entities, "general", index, polygon_matches)
        logging.info(f"Processed FireFigthingingInstallation data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f"Processing FireFigthingingInstallation  Only Closed Poly data...")
        step49_start = time.perf_counter()
        FireFigthingingInstallationDict1 = self._ffi_layer_dict(entities, "closed", index, polygon_matches)
        logging.info(f"Processed FireFigthingingInstallation data {time.perf_counter() - step49_start:.2f} sec.")

        logging.info(f"Processing FireFigthingingInstallation For SitePlan   data...")
        step49_start = time.perf_counter()
        FFI_DictSitePlan = self._ffi_layer_dict(entities, "site", index, polygon_matches)
        logging.info(f"Processed FireFigthingingInstallation data {time.perf_counter() - step49_start:.2f} sec.")

        return FireFigthingingInstallationDict, FireFigthingingInstallationDict1, FFI_DictSitePlan

    def FFI_Label_Block_Name(self,Block_Name):

        if Block_Name.lower().replace(" ",""):

            if "nv_firefightinginstallation" in Block_Name.lower().replace(" ",""):
                return ["Non Return valve"]
            elif "butvalve_firefightinginstallation" in Block_Name.lower().replace(" ",""):
                return ["Butterfly Valve"]
            elif "sd_firefightinginstallation" in Block_Name.lower().replace(" ",""):
                return ["Hose Reel Drum"]
            elif "wcn_firefightinginstallation" in Block_Name.lower().replace(" ",""):
                return ["Water Curtain Nozzle"]


    def Fire_wall_Dict(self, Fire_wall):

        FireWallDict = {}

        try:
            polygon_entities = []
            text_entities = []

            # -------------------------------------------------
            # STEP 1: Collect direct and block-contained entities
            # -------------------------------------------------
            for entity in Fire_wall:
                try:
                    entity_type = entity.dxftype()

                    if entity_type == "INSERT":

                        block_id = entity.dxf.handle

                        try:
                            block_entities = list(
                                entity.virtual_entities()
                            )
                        except Exception:
                            logging.error(
                                f"Block extraction error: {block_id}\n"
                                f"{traceback.format_exc()}"
                            )
                            continue

                        for index, sub_entity in enumerate(block_entities):

                            sub_type = sub_entity.dxftype()

                            if (
                                    sub_type == "LWPOLYLINE"
                                    and sub_entity.closed
                            ):
                                polygon_entities.append(sub_entity)

                            elif sub_type in ("TEXT", "MTEXT"):
                                text_entities.append(
                                    (sub_entity, block_id, index)
                                )

                    else:

                        if (
                                entity_type == "LWPOLYLINE"
                                and entity.closed
                        ):
                            polygon_entities.append(entity)

                        elif entity_type in ("TEXT", "MTEXT"):
                            text_entities.append(
                                (entity, None, None)
                            )

                except Exception:
                    logging.error(traceback.format_exc())
                    continue

            if not text_entities:
                return FireWallDict

            # Build and repair each wall once, keeping the original DXF order.
            from shapely.strtree import STRtree
            walls = []
            for FireWall_poly in polygon_entities:
                try:
                    points = [pt[:2] for pt in FireWall_poly.get_points()]
                    if len(points) < 3:
                        continue
                    polygon = Polygon(points)
                    if not polygon.is_valid:
                        polygon = polygon.buffer(0)
                    if polygon.is_empty or polygon.geom_type != "Polygon":
                        continue
                    walls.append((polygon, polygon.area))
                except Exception:
                    logging.error(traceback.format_exc())
                    continue

            wall_tree = STRtree([polygon for polygon, _ in walls])

            for FireWall_text, block_id, sub_index in text_entities:
                try:
                    if FireWall_text.dxftype() == "TEXT":
                        FireWall_Label = FireWall_text.dxf.text
                    else:
                        FireWall_Label = FireWall_text.plain_text()

                    if not FireWall_Label or not FireWall_Label.strip():
                        continue

                    # Get original handle if available
                    FireWall_Label_ID = FireWall_text.dxf.get(
                        "handle", None
                    )

                    # Generate fallback ID if handle is missing
                    if not FireWall_Label_ID:

                        if block_id:
                            FireWall_Label_ID = (
                                f"{block_id}"
                            )
                        else:
                            FireWall_Label_ID = (
                                f"FW_LABEL_{len(FireWallDict) + 1}"
                            )

                    # Get label insertion point
                    insert_point = FireWall_text.dxf.insert

                    FireWallLabel_point = Point(
                        insert_point[0],
                        insert_point[1]
                    )

                    min_area = float("inf")
                    selected_polygon = None

                    # PolygonContainPoint rounds distances to one decimal. Keep a
                    # wider search envelope and let the original predicate decide.
                    x, y = FireWallLabel_point.x, FireWallLabel_point.y
                    search_area = box(x - 0.1, y - 0.1, x + 0.1, y + 0.1)
                    # Tree results are unordered. On equal areas the first wall wins.
                    for position in sorted(wall_tree.query(search_area)):
                        polygon, area = walls[position]
                        if area < min_area and self.PolygonContainPoint(
                                poly=polygon, point=FireWallLabel_point):
                            min_area = area
                            selected_polygon = polygon

                    # Save matched label and polygon
                    if selected_polygon is not None:
                        FireWallDict[FireWall_Label_ID] = [
                            FireWall_Label,
                            selected_polygon
                        ]

                    else:
                        logging.warning(
                            f'Text #REF ({FireWall_Label_ID}) '
                            f'"{FireWall_Label}" not inside any polygon'
                        )

                except Exception:
                    logging.error(traceback.format_exc())
                    continue

        except Exception:
            logging.error(traceback.format_exc())

        return FireWallDict

    def Fire_wall_Hatch_Dict(self, Fire_wall):
        """
        Process _FireWall layer:
        1) Extract polygons and labels → FireWallDict
        2) Extract hatch points as Shapely Polygons → FW_hatch_dict
        """
        FireWallDict = dict()
        FW_hatch_dict = dict()

        try:
            # Separate polygon and text entities
            polygon_entities = [fw_poly for fw_poly in Fire_wall if fw_poly.dxftype() == 'LWPOLYLINE' and fw_poly.closed]

            text_entities = [FW_Text for FW_Text in Fire_wall if FW_Text.dxftype() in ('TEXT', 'MTEXT')]

            # Process polygons and labels
            label_index = _FFIDataIndex()
            for FireWall_poly in polygon_entities:
                try:
                    FireWallPoly_ID = FireWall_poly.dxf.handle

                    FireWall_polygon_pts = [fp[0:2] for fp in FireWall_poly.get_points()]

                    if len(FireWall_polygon_pts) < 3:
                        continue

                    FireWall_polygon_points = Polygon(FireWall_polygon_pts)

                    if FireWall_polygon_points.is_empty or not FireWall_polygon_points.is_valid:
                        continue

                    FireWallContainsLabel = []

                    for FireWall_text in label_index.texts(text_entities, FireWall_polygon_points):

                        FireWall_Label = (
                            FireWall_text.dxf.text
                            if FireWall_text.dxftype() == 'TEXT'
                            else FireWall_text.plain_text()
                        )

                        if not FireWall_Label.strip():
                            continue

                        FireWall_Label_ID = FireWall_text.dxf.handle

                        FireWallLabel_point = Point(FireWall_text.dxf.insert[0],FireWall_text.dxf.insert[1])

                        # Check text insertion point inside polygon
                        if FireWall_polygon_points.contains(FireWallLabel_point):
                            FireWallContainsLabel.append({
                                'text_id': FireWall_Label_ID,
                                'text': FireWall_Label
                            })

                    # Add polygon ONLY if text exists inside it
                    if FireWallContainsLabel:

                        FireWallDict[FireWallPoly_ID] = {
                            'polygon': FireWall_polygon_points,
                            'labels': FireWallContainsLabel
                        }

                    else:
                        logging.warning(
                            f'Polygon #REF ({FireWallPoly_ID}) Missing Label'
                        )

                except Exception:
                    logging.error(traceback.format_exc())
                    continue

            # -------------------------
            # Process HATCHING
            # -------------------------
            firewall_hatches = [FW_Hatch for FW_Hatch in Fire_wall if FW_Hatch.dxftype() == 'HATCH']

            for FW_Hatch in firewall_hatches:
                try:
                    all_Hatch_paths = []

                    for FWall_hatch in FW_Hatch.paths:
                        # Fire_hatch_ID = FW_Hatch.dxf.handle
                        Hatch_points = []

                        if isinstance(FWall_hatch, PolylinePath):
                            for Hatch_point in FWall_hatch.vertices:
                                Hatch_points.append((Hatch_point[0], Hatch_point[1]))

                        elif isinstance(FWall_hatch, EdgePath):
                            for hatch_edge in FWall_hatch.edges:
                                if isinstance(hatch_edge, LineEdge):
                                    Hatch_points.append((hatch_edge.start[0], hatch_edge.start[1]))
                                    Hatch_points.append((hatch_edge.end[0], hatch_edge.end[1]))
                                elif isinstance(hatch_edge, ArcEdge):
                                    Hatch_points.append((hatch_edge.start_point[0], hatch_edge.start_point[1]))
                                    Hatch_points.append((hatch_edge.end_point[0], hatch_edge.end_point[1]))
                                elif isinstance(hatch_edge, EllipseEdge):
                                    Hatch_points.append((hatch_edge.start_point[0], hatch_edge.start_point[1]))
                                    Hatch_points.append((hatch_edge.end_point[0], hatch_edge.end_point[1]))
                                elif isinstance(hatch_edge, SplineEdge):
                                    Hatch_points.append((hatch_edge.start[0], hatch_edge.start[1]))
                                    Hatch_points.append((hatch_edge.end[0], hatch_edge.end[1]))

                        if Hatch_points:
                            # remove duplicates while keeping order
                            hatching_set = set()
                            points_unique = []
                            for FW_Hatch_p in Hatch_points:
                                if FW_Hatch_p not in hatching_set:
                                    points_unique.append(FW_Hatch_p)
                                    hatching_set.add(FW_Hatch_p)
                            all_Hatch_paths.append(points_unique)

                    # Convert each boundary path to Shapely Polygon
                    for FWH_points in all_Hatch_paths:
                        if len(FWH_points) >= 3:
                            FW_hatch_dict[FW_Hatch.dxf.handle] = Polygon(FWH_points)

                except Exception:
                    logging.error(traceback.format_exc())
                    continue

        except Exception:
            logging.error(traceback.format_exc())

        return [FireWallDict, FW_hatch_dict]

    def AccessoryUseLayerDict(self, AccessoryUse_Data):
        AccessoryUseDict = {}

        try:
            texts = [e for e in AccessoryUse_Data if e.dxftype() in ['TEXT', 'MTEXT']]
            polygons = [e for e in AccessoryUse_Data if e.dxftype() == 'LWPOLYLINE' and e.closed]

            polygon_index = _FFIDataIndex()

            def as_polygon(entity):
                return Polygon([pt[0:2] for pt in entity.get_points()])

            for text_entity in texts:
                try:

                    label = text_entity.dxf.text if text_entity.dxftype()=="TEXT" else text_entity.plain_text()

                    label_id = text_entity.dxf.handle

                    insert_point = getattr(text_entity.dxf, 'insert', None)
                    if insert_point is None:
                        logging.warning(f"Warning: Missing insert point for text entity {label_id}")
                        continue

                    point = Point([insert_point[0], insert_point[1]])

                    min_area = float("inf")
                    min_poly = None

                    # Keep DXF order: when rounded areas tie, the first match wins.
                    candidates = polygon_index.near(
                        "accessory_use", point, lambda: polygons, as_polygon
                    )
                    for poly_entity, poly_points in candidates:
                        try:
                            # If indexing fails, process the original entities in order.
                            if poly_points is None:
                                poly_points = as_polygon(poly_entity)
                            if self.PolygonContainPoint(poly=poly_points, point=point):
                                area = round(poly_points.area, 2)
                                if area < min_area:
                                    min_area = area
                                    min_poly = poly_points
                        except Exception:

                            logging.error(traceback.format_exc())
                            continue

                    if min_poly:
                        AccessoryUseDict[label_id] = [label, min_poly, min_area]

                except Exception:

                    logging.error(traceback.format_exc())
                    continue

        except Exception:

            logging.error(traceback.format_exc())

        return AccessoryUseDict

    def LobbyDict(self,entities):

        LobbyDict = dict()
        try:
            text_entities = [text_entity for text_entity in entities if text_entity.dxftype() in ("TEXT", "MTEXT")]
            polygon_entities = [poly_entity for poly_entity in entities if poly_entity.dxftype() == 'LWPOLYLINE'
                                and poly_entity.closed]

            label_index = _FFIDataIndex()
            for poly_entity in polygon_entities:
                try:
                    poly_pts = poly_entity.get_points("xy")
                    if len(poly_pts) < 3:
                        continue
                    Poly_id = poly_entity.dxf.handle

                    PolygonPoints = Polygon(poly_pts)

                    PolygonContainLabels = []

                    for text_entity in label_index.texts(text_entities, PolygonPoints):
                        try:
                            text_id = text_entity.dxf.handle
                            text_Properties = text_entity.dxfattribs()
                            text_label = text_Properties.get(
                                'text') if text_entity.dxftype() == 'TEXT' else text_entity.plain_text()

                            f_text_label = text_label.lower().replace(" ", "").replace("\n", "")
                            if f_text_label == "":
                                continue

                            if "lobby" in f_text_label:

                                text_pts = (text_entity.dxf.insert[0],text_entity.dxf.insert[1])
                                textPoint = Point(text_pts)

                                if (PolygonPoints.contains(textPoint)
                                        or PolygonPoints.touches(textPoint)
                                        or round(PolygonPoints.distance(textPoint),
                                                 1) == 0.0):
                                    PolygonContainLabels.append(
                                        (text_id, text_label, PolygonPoints))

                        except Exception:

                            logging.error(traceback.print_exc())

                    if PolygonContainLabels:
                        for lobby in PolygonContainLabels:
                            LobbyDict[lobby[0]] = lobby[1:]
                    else:
                        logging.warning(
                            f'Missing Label For _AccessoryUse Of AccessoryUse Layer Polygon ({Poly_id}).')

                except Exception:

                    logging.error(traceback.print_exc())

        except Exception:

            logging.error(traceback.print_exc())

        return LobbyDict

    def PumpHouseDict(self, PumpHouseEntities):

        PumpHouseDict = dict()
        try:
            text_entities=[PumpHouse_Textentity for PumpHouse_Textentity in PumpHouseEntities if PumpHouse_Textentity.dxftype() in ("TEXT","MTEXT")]
            polygon_entities=[PumpHouse_Polyentity for PumpHouse_Polyentity in PumpHouseEntities if PumpHouse_Polyentity.dxftype() == 'LWPOLYLINE'
                              and PumpHouse_Polyentity.closed]

            label_index = _FFIDataIndex()
            for PumpHouse_Polyentity in polygon_entities:
                try:
                    polygon_coords = [php[0:2] for php in PumpHouse_Polyentity.get_points()]
                    if len(polygon_coords) < 3:
                        continue
                    PumpHousePolgonId = PumpHouse_Polyentity.dxf.handle
                    PumpHousePolygonPoints = Polygon(np.array(polygon_coords))
                    PumpHousePolygonContainLabels = []

                    for PumpHouse_Textentity in label_index.texts(text_entities, PumpHousePolygonPoints):
                        try:
                            PumpHousetext_id = PumpHouse_Textentity.dxf.handle
                            PumpHouse_Properties = PumpHouse_Textentity.dxfattribs()
                            lobby_name = PumpHouse_Properties.get(
                                'text') if PumpHouse_Textentity.dxftype() == 'TEXT' else PumpHouse_Textentity.plain_text()

                            filtered_lobby_name = lobby_name.lower().replace(" ", "").replace("\n", "")
                            if filtered_lobby_name=="":
                                continue

                            if "pumphouse" in filtered_lobby_name:
                                PumpHouse_pts = PumpHouse_Properties.get('insert')
                                if PumpHouse_pts is None:
                                    continue
                                PumpHousetextPoint = Point([PumpHouse_pts[0], PumpHouse_pts[1]])
                                if (PumpHousePolygonPoints.contains(PumpHousetextPoint)
                                        or PumpHousePolygonPoints.touches(PumpHousetextPoint)
                                        or round(PumpHousePolygonPoints.distance(PumpHousetextPoint),
                                                 1) == 0.0):
                                    PumpHousePolygonContainLabels.append(
                                        (PumpHousetext_id, lobby_name, PumpHousePolygonPoints))
                        except Exception:

                            logging.error(traceback.print_exc())

                    if PumpHousePolygonContainLabels:
                        for pumphouse in PumpHousePolygonContainLabels:
                            PumpHouseDict[pumphouse[0]] = pumphouse[1:]
                    else:
                        logging.warning(
                            f'Missing Label For _AccessoryUse Of AccessoryUse Layer Polygon ({PumpHousePolgonId}).')

                except Exception:

                    logging.error(traceback.print_exc())

        except Exception:

            logging.error(traceback.print_exc())

        return PumpHouseDict

    def FireDoorDict(self, FireDoorData):

        FireDoorDict = dict()
        try:

            polygon_entities=[FireDoor_poly for FireDoor_poly in FireDoorData if FireDoor_poly.dxftype() == 'LWPOLYLINE'
                              and FireDoor_poly.closed]
            text_entities = [FireDoor_text for FireDoor_text in FireDoorData if FireDoor_text.dxftype() in ('TEXT', 'MTEXT')]

            label_index = _FFIDataIndex()

            def door_labels():
                for entity in text_entities:
                    label = entity.dxf.text if entity.dxftype() == "TEXT" else entity.plain_text()
                    if label != "":
                        yield entity.dxf.handle, label, label_index.insertion(entity)

            for FireDoor_poly in polygon_entities:
                try:
                    FireDoorPoly_ID = FireDoor_poly.dxf.handle
                    FireDoor_polygon_pts=[fdp[0:2] for fdp in FireDoor_poly.get_points()]

                    if len(FireDoor_polygon_pts)<3:
                        continue

                    FireDoor_polygon_points = Polygon(FireDoor_polygon_pts)

                    fire_door_width = max([round(LineString([[line.dxf.start[0], line.dxf.start[1]], [line.dxf.end[0], line.dxf.end[1]]]).length,2) for line in FireDoor_poly.virtual_entities() if line.dxftype() == 'LINE'])

                    # Keep every matching label in DXF order, including near-boundary
                    # points accepted by the original distance check.
                    candidates = label_index.near(
                        "fire_door_labels", FireDoor_polygon_points, door_labels, lambda item: item[2]
                    )
                    matches = [
                        (label_id, label, point)
                        for (label_id, label, point), _ in candidates
                        if self.PolygonContainPoint(poly=FireDoor_polygon_points, point=point)
                    ]

                    # Finish matching before updating the dictionary so a malformed
                    # label cannot leave a partially processed door in the report.
                    if matches:
                        for label_id, label, point in matches:
                            FireDoorDict[label_id] = [label, FireDoor_polygon_points, point, fire_door_width]
                    else:
                        logging.warning(f'Polygon #REF ({FireDoorPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())
        return FireDoorDict

    def CarpetAreaLayerDict(self, CarpetArea):

        CarpetAreaDict = dict()
        try:

            polygon_entities=[CarpetArea_poly for CarpetArea_poly in CarpetArea if CarpetArea_poly.dxftype() == 'LWPOLYLINE'
                              and CarpetArea_poly.closed]

            text_entities=[CarpetArea_text for CarpetArea_text in CarpetArea if CarpetArea_text.dxftype() in ('TEXT','MTEXT')]

            label_index = _FFIDataIndex()
            for CarpetArea_poly in polygon_entities:
                try:
                    CarpetAreaPoly_ID = CarpetArea_poly.dxf.handle

                    CarpetArea_polygon_pts=[fdp[0:2] for fdp in CarpetArea_poly.get_points()]

                    if len(CarpetArea_polygon_pts)<3:
                        continue

                    CarpetArea_polygon_points = Polygon(CarpetArea_polygon_pts)

                    CarpetAreaContainsLabel = []

                    for CarpetArea_text in label_index.texts(text_entities, CarpetArea_polygon_points):

                        if CarpetArea_text.dxftype() == 'TEXT' or CarpetArea_text.dxftype() == 'MTEXT':

                            CarpetArea_Label = CarpetArea_text.dxf.text if CarpetArea_text.dxftype() == 'TEXT' else CarpetArea_text.plain_text()

                            if CarpetArea_Label=="":
                                continue

                            CarpetArea_Label_ID = CarpetArea_text.dxf.handle

                            CarpetAreaLabel_point = Point([CarpetArea_text.dxf.insert[0], CarpetArea_text.dxf.insert[1]])

                            if self.PolygonContainPoint(poly=CarpetArea_polygon_points,point=CarpetAreaLabel_point):

                                CarpetAreaContainsLabel.append([CarpetArea_Label_ID, CarpetArea_Label, CarpetArea_polygon_points])
                                break

                    if CarpetAreaContainsLabel != [] and CarpetAreaContainsLabel is not None:

                        for CarpetArea_data in CarpetAreaContainsLabel:

                            CarpetAreaDict[CarpetArea_data[0]] = CarpetArea_data[1:]
                    else:
                        logging.warning(f'Polygon #REF ({CarpetAreaPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())
        return CarpetAreaDict

    def FireDrivewayLayerDict(self, FireDrivewayData):

        FireDrivewayDict = dict()
        try:
            text_entities = [FireDriveway_text for FireDriveway_text in FireDrivewayData if
                             FireDriveway_text.dxftype() in ('TEXT', 'MTEXT')]
            polygon_entities = [FireDriveway_poly for FireDriveway_poly in FireDrivewayData if
                                FireDriveway_poly.dxftype() == 'LWPOLYLINE' and FireDriveway_poly.closed]
            center_polylines = [FireDriveway_poly for FireDriveway_poly in FireDrivewayData if
                                FireDriveway_poly.dxftype() == 'LWPOLYLINE' and not FireDriveway_poly.closed]

            for FireDriveway_text in text_entities:

                FireDriveway_Label = FireDriveway_text.dxf.text if FireDriveway_text.dxftype() == 'TEXT' else FireDriveway_text.plain_text()

                FireDriveway_Label_ID = FireDriveway_text.dxf.handle

                FireDrivewayLabel_point = Point([FireDriveway_text.dxf.insert[0], FireDriveway_text.dxf.insert[1]])

                FireDrivewaypolygons = []

                for FireDriveway_poly in polygon_entities:
                    try:
                        FireDrivewayPoly_ID = FireDriveway_poly.dxf.handle

                        FireDriveway_polygon_pts = [bp[0:2] for bp in FireDriveway_poly.get_points()]

                        if len(FireDriveway_polygon_pts) < 3:
                            continue

                        FireDriveway_polygon_points = Polygon(FireDriveway_polygon_pts)

                        if FireDriveway_polygon_points.contains(FireDrivewayLabel_point) or round(
                                FireDriveway_polygon_points.distance(FireDrivewayLabel_point), 1) == 0.0:
                            FireDrivewaypolygons.append(
                                [FireDrivewayPoly_ID, FireDriveway_Label, FireDriveway_polygon_points,
                                 FireDriveway_poly])

                    except Exception:
                        logging.error(traceback.print_exc())
                        continue

                if FireDrivewaypolygons:

                    for FireDriveway_data in FireDrivewaypolygons:

                        list_center_entities = []

                        for cen_line_entity in center_polylines:

                            if str(cen_line_entity.dxf.linetype).lower() == "center":

                                center_line = [
                                    True if round(FireDriveway_data[2].distance(Point(pts)), 1) == 0.0 else False for
                                    pts in cen_line_entity.get_points("xy")]
                                if all(center_line):
                                    list_center_entities.append(cen_line_entity)

                        if not list_center_entities:
                            logging.warning(
                                f"Missing CenterLine in #REF({FireDriveway_data[0]}) of {FireDriveway_data[1]}.")

                        holse_polygons = []

                        for FireDriveway_holes in polygon_entities:
                            try:
                                holes_poly_pts = [fdh_pts[0:2] for fdh_pts in FireDriveway_holes.get_points()]
                                if len(holes_poly_pts) < 3:
                                    continue
                                holse_polygon = Polygon(holes_poly_pts)

                                if FireDriveway_data[2].contains(holse_polygon) and not FireDriveway_data[2].equals(
                                        holse_polygon):
                                    holse_polygons.append(holse_polygon)
                            except Exception:
                                logging.error(traceback.print_exc())
                                continue

                        if holse_polygons:
                            holsex_polygon = Polygon(shell=FireDriveway_data[2].exterior.coords,
                                                     holes=[inner_polygon.exterior.coords for inner_polygon in
                                                            holse_polygons])

                            FireDrivewayDict[FireDriveway_data[0]] = (
                            FireDriveway_data[1], holsex_polygon, FireDriveway_data[3], list_center_entities)

                        else:

                            FireDrivewayDict[FireDriveway_data[0]] = (
                            FireDriveway_data[1], FireDriveway_data[2], FireDriveway_data[3], list_center_entities)
                else:
                    logging.warning(f'LABEL #REF ({FireDriveway_Label_ID}) Missing Label')

        except Exception:
            logging.error(traceback.print_exc())
        return FireDrivewayDict

    def RefugeAreaDict(self, RefugeAreaData):

        RefugeAreaDict = dict()
        try:
            polygon_entities=[RefugeArea_poly for RefugeArea_poly in RefugeAreaData if RefugeArea_poly.dxftype() == 'LWPOLYLINE' and RefugeArea_poly.closed]

            text_entities=[RefugeArea_text for RefugeArea_text in RefugeAreaData if RefugeArea_text.dxftype() in ('TEXT','MTEXT')]

            label_index = _FFIDataIndex()
            for RefugeArea_poly in polygon_entities:

                try:

                    RefugeAreaPoly_ID = RefugeArea_poly.dxf.handle
                    RefugeArea_polygon_pts=[rap[0:2] for rap in RefugeArea_poly.get_points()]

                    if len(RefugeArea_polygon_pts)<3:
                        continue

                    RefugeArea_polygon_points = Polygon(RefugeArea_polygon_pts)

                    RefugeAreaContainsLabel = []

                    for RefugeArea_text in label_index.texts(text_entities, RefugeArea_polygon_points):

                        RefugeArea_Label = RefugeArea_text.dxf.text if RefugeArea_text.dxftype() == 'TEXT' else RefugeArea_text.plain_text()

                        if RefugeArea_Label=="":
                           continue

                        RefugeArea_Label_ID = RefugeArea_text.dxf.handle

                        RefugeAreaLabel_point = Point([RefugeArea_text.dxf.insert[0], RefugeArea_text.dxf.insert[1]])

                        if self.PolygonContainPoint(poly=RefugeArea_polygon_points,point=RefugeAreaLabel_point):

                            RefugeAreaContainsLabel.append([RefugeArea_Label_ID, RefugeArea_Label, RefugeArea_polygon_points])

                    if RefugeAreaContainsLabel != [] and RefugeAreaContainsLabel is not None:

                        for RefugeArea_data in RefugeAreaContainsLabel:

                            RefugeAreaDict[RefugeArea_data[0]] = RefugeArea_data[1:]
                    else:
                        logging.warning(f'Polygon #REF ({RefugeAreaPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())

        return RefugeAreaDict

    def PropWorkDict(self,QueryEntities):
        """
        :param QueryEntities:
        :return {"label_id":["label_name","label_polygon"]}:
        """
        label_polyDict = dict()
        try:
            polygon_entities=[Polyentity for Polyentity in QueryEntities if Polyentity.dxftype() == 'LWPOLYLINE' and Polyentity.closed]
            text_entities=[Textentity for Textentity in QueryEntities if Textentity.dxftype() in ('MTEXT',"TEXT")]
            label_index = _FFIDataIndex()
            for Polyentity in polygon_entities:
                try:
                    PolygonId = Polyentity.dxf.handle

                    Polygon_pts=[pp[0:2] for pp in Polyentity.get_points()]

                    if len(Polygon_pts)<3:
                        continue

                    PolygonPoints = Polygon(np.array(Polygon_pts))

                    PolygonContainLabels = []

                    for Textentity in label_index.texts(text_entities, PolygonPoints):

                        text_id = Textentity.dxf.handle

                        Properties = Textentity.dxfattribs()

                        label_name = Properties.get(
                            'text') if Textentity.dxftype() == 'TEXT' else Textentity.plain_text()

                        if label_name=="":
                            continue
                        if label_name.lower() not in ("east", "west", "north", "south"):

                            pts = Properties.get('insert')

                            textPoint = Point(np.array([pts[0],pts[1]]))

                            if PolygonPoints.contains(textPoint) == True or round(PolygonPoints.distance(textPoint),
                                                                        1) == 0.0:
                                PolygonContainLabels.append((text_id, label_name, PolygonPoints))

                    if PolygonContainLabels != [] and len(PolygonContainLabels) > 0:

                        for list_d in PolygonContainLabels:
                            label_polyDict[list_d[0]] = list_d[1:]

                    else:

                        logging.warning(f'Missing Label For _ProposedWork Layer Polygon REF# ({PolygonId}).')
                except Exception:
                    logging.error(traceback.print_exc())
                    continue
        except Exception:
            logging.error(traceback.print_exc())
        return label_polyDict

    def RaillingLayerDict(self,railingData):

        RailingDict = dict()
        try:
            for Railling_text in railingData:

                if Railling_text.dxftype() == 'TEXT' or Railling_text.dxftype() == 'MTEXT':

                    Railling_Label = Railling_text.dxf.text if Railling_text.dxftype() == 'TEXT' else Railling_text.plain_text()

                    Railling_Label_ID = Railling_text.dxf.handle

                    Railling_point = Point(
                        [Railling_text.dxf.insert[0], Railling_text.dxf.insert[1]])

                    filter_railing_label=Railling_Label.lower()
                    filter_railing_label=filter_railing_label.replace(" ","")

                    if filter_railing_label=="":
                        continue

                    if any(x in filter_railing_label for x in ("railing","raillings","railling","railings")):

                        Raillinglines= []
                        for railing_line in railingData:

                            if railing_line.dxftype() == 'LINE' or (railing_line.dxftype() == 'LWPOLYLINE' and railing_line.closed==False):

                                line_points=[(railing_line.dxf.start[0],railing_line.dxf.start[1]),(railing_line.dxf.end[0],railing_line.dxf.end[1])] if railing_line.dxftype()=="LINE" else railing_line.get_points("xy")

                                RaillingPoly_ID = railing_line.dxf.handle

                                Railling_line_points = LineString(line_points)

                                if Railling_line_points.touches(Railling_point) or round(Railling_line_points.distance(Railling_point),1)==0.0:

                                    Raillinglines.append(
                                        [RaillingPoly_ID, Railling_Label, Railling_line_points])

                        if Raillinglines:

                            for railing in Raillinglines:
                                RailingDict[railing[0]]=railing[1:]

                        else:
                            logging.warning(f'{Railling_Label} LABEL #REF ({Railling_Label_ID}) Missing Line')

        except Exception:
            logging.error(traceback.print_exc())

        return RailingDict

    def checkString4AlphaDigits(self,nameOfFloor: str):

        nameOfFloor = nameOfFloor.upper()

        word2RemoveList = ['|', 'TYPICAL', 'FLOOR', 'PLAN']

        pIndex = nameOfFloor.find("|")

        if pIndex > -1:

            nameOfFloor = nameOfFloor[pIndex:].upper()

        for word2Remove in word2RemoveList:

            nameOfFloor = nameOfFloor.replace(word2Remove, "")

        # nameOfFloor_Check = re.sub(r'|\s|\t|\,|\-|\*|', '', nameOfFloor)

        nameOfFloor_Check = re.sub(r'[\s\t,\-*]', '', nameOfFloor)

        isAlpha = nameOfFloor_Check.isalpha()  # check if string is only alpha a-z

        isAlphaNum = nameOfFloor_Check.isalnum()  # check if string has digits and alpha

        isDigits = nameOfFloor_Check.isnumeric()  # only digits

        # print("check str",nameOfFloor_Check )
        # print ("  Alpha, isAlphaNum, has Digits ", isAlpha, isAlphaNum, isDigits)

        if (isDigits and isAlphaNum and not (isAlpha)):

            return "DIGITS"

        elif ((isAlpha and isAlphaNum) and not (isDigits)):

            return "ONLYTEXT"

        elif (isAlphaNum and not (isDigits and isAlpha)):

            return "ALPHANUM"
        else:

            logging.warning("unknown, default to ALPHA ")

            return "ONLYTEXT"

    def determineFloorNumbers(self,nameOfFloor: str):

        retVal = []

        # check if string has any digits otherwise just split the string

        word2RemoveList = ['|', 'TYPICAL', 'FLOOR', 'PLAN']

        # print("The original string is : " + nameOfFloor)

        if "|" in nameOfFloor:

            nameOfFloor = nameOfFloor[nameOfFloor.find("|"):].upper()

        # clean
        for word2Remove in word2RemoveList:

            nameOfFloor = nameOfFloor.replace(word2Remove, "")

        # translate
        if ("&" in nameOfFloor):

            nameOfFloor = nameOfFloor.replace("&", ',')

        typeOfString = self.checkString4AlphaDigits(nameOfFloor)  # ALPHA, DIGITS, ALPHANUM

        # print("determined type of string as : " + typeOfString)

        if ("DIGITS" in typeOfString):  # nameOfFloor is not None and hasDigits):

            # Convert String ranges to list
            # Using sum() + list comprehension + enumerate() + split()

            # print("The original string is : " + nameOfFloor)
            # remove spaces and alphabhets
            nameOfFloor = re.sub(r'[a-z]|[A-Z]|\s|\t|\|', '', nameOfFloor)

            # print("After removing spaces/alphabhets string is now : " + nameOfFloor)

            # extract the number ranges

            # nameOfFloor = re.sub("[^0123456789\,\-]", "", nameOfFloor)
            nameOfFloor = re.sub(r"[^0-9,\-]", "", nameOfFloor)

            if (nameOfFloor[0] == "-"):
                nameOfFloor = nameOfFloor[1:]
            # print("The number range from string is : " + nameOfFloor)

            # printing original string
            # print("The string is :" + nameOfFloor)
            if (nameOfFloor[0] == ","):
                nameOfFloor = nameOfFloor[1:]
            # print("The final string is :" + nameOfFloor)
            # Convert String ranges to list
            # Using sum() + list comprehension + enumerate() + split()
            res = sum(
                ((list(range(*[int(b) + c for c, b in enumerate(a.split('-'))])) if ('-' in a or ' ' in a) else [a]) for
                 a in re.split(',|\s', nameOfFloor)), [])
            # if '-' in a else [int(a)]) for a in nameOfFloor.split(',')), [])

            # printing result
            # print("List after conversion from string : " + str(res))

            # convert them to ordinal words 1 First 2 secound 4 fourth etc ...
            wordResults = []
            for numberOfFlr in res:
                wordResults.append(num2words(numberOfFlr, to='ordinal').upper())

            retVal = wordResults

        elif ("ALPHANUM" in typeOfString):
            nameOfFloor = re.sub(r'|\s|\t|\|', '', nameOfFloor)
            # print ("after cleanup:" + nameOfFloor.strip())

            if (nameOfFloor[0] == "-"):
                nameOfFloor = nameOfFloor[1:]
            # print("The mixed word and number range is : " + nameOfFloor)

            wordResults = []

            for tok in nameOfFloor.split(","):
                if (tok.isnumeric()):
                    asword = num2words(tok, to='ordinal').upper()
                    wordResults.append(asword)
                else:
                    wordResults.append(tok)
            retVal = wordResults


        elif ("ONLYTEXT" in typeOfString):  # (not hasDigits and (","  in nameOfFloor or "-"  in nameOfFloor) ) :
            """ some have a words itself """
            words2Remove = ['FLOOR', 'PLAN', 'TYPICAL']

            # print("The original string is : " + nameOfFloor)
            for toRemove in words2Remove:
                nameOfFloor = nameOfFloor.replace(toRemove, "")

            # remove spaces
            nameOfFloor = re.sub(r'|\s|\t|\|', '', nameOfFloor)
            if ("&" in nameOfFloor):
                nameOfFloor = nameOfFloor.replace("&", ',')
            # print("After removing spaces string is now : " + nameOfFloor)

            if (nameOfFloor[0] == "-"):
                nameOfFloor = nameOfFloor[1:]
            # print("The word-number range is : " + nameOfFloor)

            # printing original string
            # print("The string is :" + nameOfFloor)
            if (nameOfFloor[0] == ","):
                nameOfFloor = nameOfFloor[1:]
                # print("The final string is :" + nameOfFloor)

            wordResults = []
            for nameStr in nameOfFloor.split(","):
                wordResults.append(nameStr)

            retVal = wordResults

        return retVal

    def ParkingLayerData(self,parking):

        ParkingDict = dict()
        try:

            text_entities=[parking_text for parking_text in parking if parking_text.dxftype() in ("MTEXT","TEXT")]
            polygon_entities=[parking_poly for parking_poly in parking if parking_poly.dxftype() == "LWPOLYLINE"
                              and parking_poly.closed]

            for parking_text in text_entities:

                try:

                    if parking_text.dxftype() == "MTEXT" or parking_text.dxftype() == "TEXT":

                        parking_text_id = parking_text.dxf.handle

                        parking_text_pts = Point([parking_text.dxf.insert[0],parking_text.dxf.insert[1]])

                        parking_label1 = parking_text.dxf.text if parking_text.dxftype() == "TEXT" else parking_text.plain_text()

                        parking_label2 = parking_label1.strip().replace(" ","")

                        parking_label = parking_label2.lower()


                        if any(parking_label == parkinglable for parkinglable in ["cp", "mp", "mech","vistors","vistorsparking"]) == True:

                            # Initialize mini_area to a very large value

                            mini_area = float('inf')

                            parking_polygon = None

                            # Loop through each 'parking' polyline

                            for parking_poly in polygon_entities:

                                # Create a Polygon using only the x and y coordinates from the polyline vertices
                                parking_poly_ptsy = [(pp[0], pp[1]) for pp in parking_poly.get_points()]

                                if len(parking_poly_ptsy) < 3:
                                    continue
                                parking_poly_pts = Polygon((pp[0], pp[1]) for pp in parking_poly.get_points())

                                if parking_poly_pts.contains(parking_text_pts)==True or round(parking_poly_pts.distance(parking_text_pts),1)==0.0:

                                    # Calculate the area of the polygon

                                    parkingarea = round(parking_poly_pts.area, 1)

                                    # If the current polygon has a smaller area, update the mini_area and polygon

                                    if mini_area > parkingarea:

                                        mini_area = parkingarea

                                        parking_polygon = parking_poly_pts

                            ParkingDict[parking_text_id] = [parking_polygon,parking_label1,parking_text]



                        elif any(parking_label == parkinglable for parkinglable in ["parking"]) == True:

                            maxi_area = 0.0

                            parking_polygon = None

                            # Loop through each 'parking' polyline

                            for parking_poly in polygon_entities:

                                parking_poly_ptsx=[(pp[0], pp[1]) for pp in parking_poly.get_points()]

                                if len(parking_poly_ptsx)<3:

                                    continue

                                parking_poly_pts = Polygon(parking_poly_ptsx)

                                if parking_poly_pts.contains(parking_text_pts) == True or round(parking_poly_pts.distance(parking_text_pts), 1) == 0.0:

                                    # Calculate the area of the polygon

                                    parkingarea = round(parking_poly_pts.area, 1)

                                    # If the current polygon has a larger area, update the maxi_area and polygon

                                    if maxi_area < parkingarea:

                                        maxi_area = parkingarea

                                        parking_polygon = parking_poly_pts

                            ParkingDict[parking_text_id] = [parking_polygon, parking_label1,parking_text]

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())
        return ParkingDict

    def Count_Pumps_With_OHT(self,*args):

        Final_List = []
        try:
            FireFightingData = args[0]
            FloorPoly = args[1]
            FloorLabel = args[2]
            Building_id = args[3]
            BuildingLabelPoly = args[4]
            Floor_id = args[5]

            Fire_Oht_Data = []
            Fire_Lmp_Data = []

            # Collect Fire OHT and Fire LPM data inside the terrace polygon
            for FireFighting_id, FireFightingLabelPoly in FireFightingData.items():
                FireFightingLabel = FireFightingLabelPoly[0].lower().replace(" ", "")
                if self.PolygonContainPoint(poly=FloorPoly, point=FireFightingLabelPoly[1]):
                    if "oht" == FireFightingLabel:
                        Fire_Oht_Data.append((FireFighting_id, FireFightingLabelPoly[0],
                                              FireFightingLabelPoly[1]))  # Store ID, Name, and Polygon
                    elif "lpm" in FireFightingLabel and "pump"in FireFightingLabel:
                        Fire_Lmp_Data.append((FireFighting_id, FireFightingLabelPoly[0],
                                              FireFightingLabelPoly[1]))  # Store ID, Name, and Polygon

            # # Process each OHT tank separately
            if Fire_Oht_Data:
                for (oht_id, oht_name, polygon_label_oht) in (Fire_Oht_Data):
                    if Fire_Lmp_Data:
                        for (lpm_id, lpm_name, polygon_label_lpm) in Fire_Lmp_Data:  # 🔹 Fixed Unpacking
                            if round(polygon_label_oht.distance(polygon_label_lpm), 2) <= 0.4:

                                FireFighting_Pumps = dict()
                                FireFighting_Pumps['BUILDING_ID'] = Building_id
                                FireFighting_Pumps['BUILDING_LABEL'] = BuildingLabelPoly
                                FireFighting_Pumps['FLOOR_ID'] = Floor_id
                                FireFighting_Pumps['FLOOR_LABEL'] = FloorLabel
                                FireFighting_Pumps['CONTAINER_ID'] = oht_id
                                FireFighting_Pumps['CONTAINER_LABEL'] = oht_name
                                FireFighting_Pumps['CONTAINER_AREA'] = str(round(polygon_label_oht.area,2))
                                FireFighting_Pumps['FIRE_FIGHTING_PUMP_ID'] = lpm_id
                                FireFighting_Pumps['FIRE_FIGHTING_PUMP'] = lpm_name

                                Final_List.append(FireFighting_Pumps)
        except Exception:
            logging.error(traceback.print_exc())

        return Final_List

    def FGateHeightData(self, *args):

        height = 0.0
        try:
            text_data = args[0]
            gate_label = args[1]

            gate_label = gate_label.lower().replace(" ","")

            text_entities=[entity for insert_entity in text_data for entity in insert_entity.virtual_entities() if entity.dxftype() in ("TEXT", "MTEXT")]

            for entity in text_entities:
                if entity.dxftype() == 'MTEXT' or entity.dxftype() == 'TEXT':
                    data_string = entity.dxf.text if entity.dxftype() == 'TEXT' else entity.plain_text()
                    data_string = data_string.lower()

                    lines = re.split(r'\n|\^j', data_string.strip())

                    data = {}

                    for line in lines:

                        if line !="":

                            line=line.replace(" ","")

                            key_value_pairs = line.split(',')

                            key = key_value_pairs[0].split(':')[0]

                            values = {pair.split(':')[0]: float(pair.split(':')[1]) for pair in key_value_pairs[1:]}

                            data[key] = values
                        else:
                            data['w']={'height': 0.0, 'depth': 0.0,"width":0.0}

                    if data.get(gate_label) is not None:

                        for x, value in data.items():

                            if x == gate_label:

                                height = value.get('height')

        except Exception:
            logging.error(traceback.print_exc())
        return height

    def FGateHeightLength_Depth(self,*args):

        Gate_Data_list = []
        try:
            GateDictData = args[0]
            FiregateHeight = args[1]

            for Gate_ID ,GateLabelPoly in GateDictData.items():

                dist = []

                for virtual_poly in GateLabelPoly[2].virtual_entities():

                    if virtual_poly.dxftype() == "LINE":

                        start_point = [virtual_poly.dxf.start[0], virtual_poly.dxf.start[1]]

                        end_point = [virtual_poly.dxf.end[0], virtual_poly.dxf.end[1]]

                        Line_Pts = LineString([start_point,end_point])

                        for virtual_poly1 in GateLabelPoly[2].virtual_entities():

                            if virtual_poly1.dxftype() == "LINE":

                                start_point1 = [virtual_poly1.dxf.start[0], virtual_poly1.dxf.start[1]]

                                end_point1 = [virtual_poly1.dxf.end[0], virtual_poly1.dxf.end[1]]

                                Line_Pts1 = LineString([start_point1, end_point1])

                                GateData = (round(Line_Pts.distance(Line_Pts1), 1))

                                if GateData != 0.0:

                                    dist.append(GateData)

                Depth = min(dist)

                Width = max(dist)

                height1 = self.FGateHeightData(FiregateHeight,GateLabelPoly[0])

                tempDict = dict()

                tempDict["ENT_GATE_ID"] = str(Gate_ID)

                tempDict["ENT_GATE_LABEL"] = str(GateLabelPoly[0])

                tempDict["DEPTH"] = str(Depth)

                tempDict["WIDTH"] = str(Width)

                tempDict["HEIGHT"] = str(height1)


                Gate_Data_list.append(tempDict)
        except Exception:
            logging.error(traceback.print_exc())
        return Gate_Data_list

    def FireGateLayerData(self,FireGateLayer):

        GateDict = dict()
        try:
            polygon_entities=[Gate_poly for Gate_poly in FireGateLayer if Gate_poly.dxftype() == 'LWPOLYLINE' and Gate_poly.closed]
            text_entities=[Gate_text for Gate_text in FireGateLayer if Gate_text.dxftype() in ("TEXT","MTEXT")]

            for Gate_poly in polygon_entities:
                try:
                    Gate_poly_pts=[lp[0:2] for lp in Gate_poly.get_points()]

                    if len(Gate_poly_pts)<3:
                        continue

                    Gate_polygon_points = Polygon(Gate_poly_pts)

                    GateContainsLabel = []

                    for Gate_text in text_entities:

                        Gate_Label = Gate_text.dxf.text if Gate_text.dxftype() == 'TEXT' else Gate_text.plain_text()

                        if Gate_Label is None:
                            continue

                        Gate_Label_ID = Gate_text.dxf.handle

                        GateLabel_point = Point([Gate_text.dxf.insert[0], Gate_text.dxf.insert[1]])

                        if self.PolygonContainPoint(poly=Gate_polygon_points,point=GateLabel_point):

                            GateContainsLabel.append([Gate_Label_ID, Gate_Label, Gate_polygon_points,Gate_poly])

                    if GateContainsLabel:

                        for Gate_data in GateContainsLabel:

                            GateDict[Gate_data[0]] = Gate_data[1:]

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())
        return GateDict

    def FloorContains_Sprinkler(self,*args):

        block_entity_list = []
        try:
            floorData = args[0]
            sprinkler_block = args[1]
            for block_entity in sprinkler_block:

                block_points_insert = Point([block_entity.dxf.insert[0],block_entity.dxf.insert[1]])

                if floorData.contains(block_points_insert) == True or round(floorData.distance(block_points_insert),1)==0.0:

                    block_entity_list.append(block_entity)
        except Exception:
            logging.error(traceback.print_exc())
        return block_entity_list

    def DataContains_Sprinkler(self, *args):

        roomListData = []
        try:
            roomData = args[0]
            sprinkler_block_pts = args[1]

            for roomdata in roomData:



                sprinklerPT_count = 0
                sprinklerPT_type = "null"
                sprinklerSW_count = 0
                sprinklerSW_type = "null"
                sprinklerUP_count = 0
                sprinklerUP_type = "null"
                sprinklerOTHER_count = 0
                sprinklerOTHER_type = set()

                for sp_block_pts in sprinkler_block_pts:

                    sprinkler_points = [
                        (
                            Point([sp_entity.dxf.insert[0], sp_entity.dxf.insert[1]]),
                            sp_entity.plain_text() if sp_entity.dxftype() == "MTEXT" else sp_entity.dxf.text
                        )
                        for sp_entity in sp_block_pts.virtual_entities()
                        if sp_entity.dxftype() in ["MTEXT", "TEXT"]
                    ]

                    for sprinkler_point, sprinkler_label in sprinkler_points:
                        if roomdata[3].contains(sprinkler_point) or round(roomdata[3].distance(sprinkler_point), 1) == 0.0:
                            filter_block_label = sprinkler_label.lower().replace(" ", "")

                            if "pt" in filter_block_label:
                                sprinklerPT_type = "PT"
                                sprinklerPT_count += 1
                            elif "sw" in filter_block_label:
                                sprinklerSW_type = "SW"
                                sprinklerSW_count += 1
                            elif "up" in filter_block_label:
                                sprinklerUP_type = "UP"
                                sprinklerUP_count += 1
                            else:
                                sprinklerOTHER_type.add(sprinkler_label)
                                sprinklerOTHER_count += 1


                if sprinklerPT_count > 0 or sprinklerSW_count > 0 or sprinklerUP_count > 0 or sprinklerOTHER_count > 0:
                    sprinklerOTHER_label = ",".join(sprinklerOTHER_type) if sprinklerOTHER_type else "null"
                    room_area = round(roomdata[3].area, 2)
                    room_id = roomdata[1].dxf.handle
                    Room_label = roomdata[2].replace("\n", " ")

                    SprinklerDict = {
                        "carpet_area_name": "None",
                        "container_id": room_id,
                        "container_label": Room_label,
                        "container_area": room_area,
                        "pt_count": sprinklerPT_count,
                        "pt_label": sprinklerPT_type,
                        "sw_count": sprinklerSW_count,
                        "sw_label": sprinklerSW_type,
                        "up_count": sprinklerUP_count,
                        "up_label": sprinklerUP_type,
                        "other_count": sprinklerOTHER_count,
                        "other_label": sprinklerOTHER_label
                    }

                    roomListData.append(SprinklerDict)
        except Exception:
            logging.error(traceback.print_exc())
        return roomListData

    def FFI_InsideSitePlan_Data(self,siteplan_dict,firefittingInstallation):

        FireFittingData = []



        try:
            for siteplan_id, siteplan_value in siteplan_dict.items():
                for ffi_id, ffi_value in firefittingInstallation.items():

                    Orignial_FFI_Lavel = ffi_value[0]
                    lebel = Orignial_FFI_Lavel.lower().replace("\n", "").replace(" ", "")

                    if siteplan_value[1].contains(ffi_value[1]) or round(siteplan_value[1].distance(ffi_value[1]),2) <= 0.05:

                        if "electricalpump" in lebel:
                            Text, Label = Orignial_FFI_Lavel.replace(".00","").replace(".0",""), "MS"
                        elif "jockeypump" in lebel or "jockerypump" in lebel:
                            Text, Label = Orignial_FFI_Lavel.replace(".00","").replace(".0",""), "JS"
                        elif "boosterpump" in lebel:
                            Text, Label = Orignial_FFI_Lavel.replace(".00","").replace(".0",""), "BP"
                        elif "dieselpump" in lebel:
                            Text, Label = Orignial_FFI_Lavel.replace(".00","").replace(".0",""), "DP"
                        elif "watercurtain" in lebel:
                            Text, Label = Orignial_FFI_Lavel.replace(".00","").replace(".0",""), "WC"
                        elif "firetank" in lebel:
                            Text, Label = Orignial_FFI_Lavel.replace(".00","").replace(".0",""), "OHT"
                        elif "sump" in lebel:
                            Text, Label = Orignial_FFI_Lavel.replace(".00","").replace(".0",""), "SUMP"
                        elif ("domestic" in lebel):
                            Text, Label = Orignial_FFI_Lavel.replace(".00", "").replace(".0", ""),"OHT"
                        elif "4-way" in lebel:
                            Text, Label = Orignial_FFI_Lavel, "4 Way Fire Bridge"
                        elif "2-way" in lebel:
                            Text, Label = Orignial_FFI_Lavel, "2 Way Fire Bridge"
                        elif lebel == "sd":
                            Text, Label = Orignial_FFI_Lavel, "Smoke Detector"
                        elif lebel == "md":
                            Text, Label = Orignial_FFI_Lavel, "Multi Detector"
                        elif lebel == "dro":
                            Text, Label = Orignial_FFI_Lavel, "Dry Riser Outlet"
                        elif lebel == "dri":
                            Text, Label = Orignial_FFI_Lavel, "Dry Riser Inlet"
                        elif lebel == "fs":
                            Text, Label = Orignial_FFI_Lavel, "Flow Switch"
                        elif lebel == "hd":
                            Text, Label = Orignial_FFI_Lavel, "Heat Detector"
                        elif lebel == "fft":
                            Text, Label = Orignial_FFI_Lavel, "Electronic Talk Back System"
                        elif lebel == "mcp" :
                            Text, Label = Orignial_FFI_Lavel, "Manual Call Points"
                        elif lebel == "hooter":
                            Text, Label = Orignial_FFI_Lavel, "Hooter"
                        elif lebel == "mbv":
                            Text, Label = Orignial_FFI_Lavel, "Motorize Butterfly Valve"
                        elif lebel == "sv":
                            Text, Label = Orignial_FFI_Lavel, "Sluice valve"
                        elif lebel == "el":
                            Text, Label = Orignial_FFI_Lavel, "Emergency Light"
                        elif lebel == "speaker":
                            Text, Label = Orignial_FFI_Lavel, "Ceiling Speaker"
                        elif lebel == "wallspeaker":
                            Text, Label = Orignial_FFI_Lavel, Orignial_FFI_Lavel
                        elif lebel == "fireexit":
                            Text, Label = Orignial_FFI_Lavel, "Exit Signal"
                        elif lebel == "bv":
                            Text, Label = Orignial_FFI_Lavel, "Ball Valve For Drain"
                        elif "0.5m/s" in lebel:
                            Text, Label = Orignial_FFI_Lavel, "Jet Fan"
                        elif "freshair" in lebel:
                            Text, Label = Orignial_FFI_Lavel, "Fresh Air"
                        elif "fire/ex" in lebel:
                            Text, Label = Orignial_FFI_Lavel, Orignial_FFI_Lavel
                        elif "firehosebox" in lebel:
                            Text, Label = Orignial_FFI_Lavel, Orignial_FFI_Lavel
                        elif "hydrantvalve" in lebel:
                            Text, Label = Orignial_FFI_Lavel, Orignial_FFI_Lavel
                        elif "nv_firefightinginstallation" in lebel:
                            Text, Label = "Non Return valve", "Non Return valve"
                        elif "butvalve_firefightinginstallation" in lebel:
                            Text, Label = "Butterfly Valve", "Butterfly Valve"
                        elif "sd_firefightinginstallation" in lebel:
                            Text, Label = "Hose Reel Drum", "Hose Reel Drum"
                        elif "wcn_firefightinginstallation" in lebel:
                            Text, Label = "Water Curtain Nozzle", "Water Curtain Nozzle"
                        elif "yardhydrant" in lebel:
                            Text, Label = Orignial_FFI_Lavel, Orignial_FFI_Lavel
                        else:
                            Text, Label = Orignial_FFI_Lavel, Orignial_FFI_Lavel


                        if Text is not None and Label is not None:
                            firefighting_dict = {
                                'BUILDING_ID': siteplan_id,
                                'BUILDING_NAME': siteplan_value[0],
                                'FLOOR_ID': siteplan_id,
                                'FLOOR_NAME': siteplan_value[0],
                                'FIRE_FIGHTING_ID': ffi_id,
                                'FIRE_FIGHTING_NAME': str(Label),
                                'FIRE_FIGHTING_LABEL': str(Text)
                            }
                            FireFittingData.append(firefighting_dict)

        except Exception:
            logging.error(traceback.print_exc())
        return FireFittingData

    def filter_fans(self,firefightingdict,fan_label="None"):

        result = {}
        for key, value in firefightingdict.items():
            if fan_label in value[0].lower().replace(" ", ""):
                result[key] = value

        return result

    def perimeter_propwork(self,PropDict):

        pwork_list = []

        for pw_id, pw_values in PropDict.items():
            prop_polygon = pw_values[1]

            # Directly find perimeter from the polygon
            perimeter = prop_polygon.length

            every_proposedwork = {
                "PROPWORK_ID": pw_id,
                "PROPWORK_LABEL": pw_values[0],
                "PROPWORK_PERIMETER": str(round(perimeter, 2))
            }
            pwork_list.append(every_proposedwork)

        return pwork_list

    def expand_floor_label(self,data_list, typical_floor_name,floor_name="FLOOR_NAME"):
        from copy import deepcopy
        """
        Duplicate each record in data_list for every floor in typical_floor_name,
        replacing the FLOOR_NAME field with the appropriate floor label.

        :param data_list: List of dictionaries (e.g., fire_data["sprinkler_data"])
        :param typical_floor_name: List of floor numbers/labels (e.g., ["1", "2", "3"])
        :return: Expanded list with updated FLOOR_NAME
        """
        expanded = []
        if not data_list:
            return expanded  # Return empty if no data

        for floor_num in typical_floor_name:
            floor_label = f"{floor_num} FLOOR PLAN"
            for item in data_list:
                new_item = deepcopy(item)
                new_item[floor_name] = floor_label
                expanded.append(new_item)

        return expanded

    # def CheckFloorTouchesWithPilnth(self, *args):
    #     SectionDict = args[0]
    #     FlInsectionDict = args[1]
    #     GLDict = args[2]
    #
    #     for section_id, Sectionpoly in SectionDict.items():
    #         for FIsection_id, FISectionpoly in FlInsectionDict.items():
    #             FloorName = FISectionpoly[0].lower().replace(" ", "")
    #
    #             if self.PolygonContainPolygon(poly1=Sectionpoly[1], poly2=FISectionpoly[1]):
    #                 for GL_id, GLpoly in GLDict.items():
    #                     if self.PolygonContainLine(poly=FISectionpoly[1], line=GLpoly[1]):
    #
    #                         if "plinth" in FloorName:
    #                             for FIsection_id1, FISectionpoly1 in FlInsectionDict.items():
    #                                 FloorName1 = FISectionpoly1[0].lower().replace(" ", "")
    #                                 if self.PolygonContainPolygon(poly1=FISectionpoly[1], poly2=FISectionpoly1[1]):
    #                                     if any(floor in FloorName1 for floor in ("stilt", "ground")) or FloorName1 == "firstfloor" :
    #                                         return FloorName1
    #                         else:
    #                             if "basement" in FloorName or "cellar" in FloorName:
    #                                 for FIsection_id1, FISectionpoly1 in FlInsectionDict.items():
    #                                     FloorName1 = FISectionpoly1[0].lower().replace(" ", "")
    #                                     if self.PolygonContainPolygon(poly1=FISectionpoly[1], poly2=FISectionpoly1[1]):
    #                                         if any(floor in FloorName1 for floor in ("stilt", "ground")) or FloorName1 == "firstfloor" :
    #
    #                                             return FloorName1
    #                             else:
    #                                 return FloorName

    def split(self, start, end, seg):  # this function used for Spliting the lines
        x_delta = (end[0] - start[0]) / float(seg)
        y_delta = (end[1] - start[1]) / float(seg)
        points = []
        for i in range(1, seg):
            pts = [start[0] + i * x_delta, start[1] + i * y_delta]
            points.append(pts)
        return [start] + points + [end]

    def fd_width(self, fd_lw_e, lw_cen_entity):

        fd_width = set()
        for fd_cline in lw_cen_entity:

            for vir_cline in fd_cline.virtual_entities():

                if vir_cline.dxftype() == 'LINE':

                    cline_pts = [(vir_cline.dxf.start[0], vir_cline.dxf.start[1]),
                                 (vir_cline.dxf.end[0], vir_cline.dxf.end[1])]

                    split_center_line = self.split(cline_pts[0], cline_pts[1], 5)[2]

                    for lwpolygon_line in fd_lw_e.virtual_entities():

                        if lwpolygon_line.dxftype() == "LINE":

                            fd_start_pts = [lwpolygon_line.dxf.start[0], lwpolygon_line.dxf.start[1]]

                            fd_end_pts = [lwpolygon_line.dxf.end[0], lwpolygon_line.dxf.end[1]]

                            fd_line = LineString([fd_start_pts, fd_end_pts])

                            if round(Point(split_center_line).distance(fd_line)) != 0:
                                fd_width.add(round(Point(split_center_line).distance(fd_line), 2))
        if fd_width:
            return round(min(fd_width) * 2, 2)
        else:
            return 0.0

    def PlotLayerDict(self,PlotData):
        PlotDict = dict()
        try:

            polygon_entities = [plot_poly for plot_poly in PlotData if
                                plot_poly.dxftype() == "LWPOLYLINE" and plot_poly.closed]
            text_entities = [plot_text for plot_text in PlotData if plot_text.dxftype() in ('TEXT', 'MTEXT')]

            label_index = _FFIDataIndex()
            for plot_poly in polygon_entities:

                try:

                    PlotPoly_ID = plot_poly.dxf.handle

                    poly_pts = [lp[0:2] for lp in plot_poly.get_points()]

                    if len(poly_pts) < 3:
                        continue

                    plot_polygon_points = Polygon(poly_pts)

                    PlotContainsLabel = []

                    for plot_text in label_index.texts(text_entities, plot_polygon_points):

                        Plot_Label = plot_text.dxf.text if plot_text.dxftype() == 'TEXT' else plot_text.plain_text()

                        if Plot_Label == "":
                            continue

                        Plot_Label_ID = plot_text.dxf.handle

                        PlotLabel_point = Point([plot_text.dxf.insert[0], plot_text.dxf.insert[1]])

                        if self.PolygonContainPoint(poly=plot_polygon_points, point=PlotLabel_point):
                            PlotContainsLabel.append([Plot_Label_ID, Plot_Label, plot_polygon_points, plot_poly])

                    if PlotContainsLabel:

                        for plot_data in PlotContainsLabel:
                            PlotDict[plot_data[0]] = plot_data[1:]

                    else:

                        logging.warning(f'Polygon #REF ({PlotPoly_ID}) Missing Label')

                except Exception:
                    logging.error(traceback.print_exc())
                    continue

        except Exception:
            logging.error(traceback.print_exc())
        return PlotDict

    def fire_drive_radius(self, Fdrivedata,Plotdata):

        lst_fd_data = []

        for plot_id, plot_data in Plotdata.items():

            plot_poly = plot_data[1]

            for fd_id, fd_data in Fdrivedata.items():
                fd_poly = fd_data[1]
                cen_lines = fd_data[3]

                if not plot_poly.contains(fd_poly):
                    continue

                fdrive_width = self.fd_width(fd_data[2], cen_lines)

                fd_radius = [round(fd_entity.dxf.radius, 2) for fd_entity in fd_data[2].virtual_entities() if
                             fd_entity.dxftype() == "ARC"]

                lst_fd = []

                for fd_entity in cen_lines:

                    lst_radius = [round(fdvir_entity.dxf.radius, 2) for fdvir_entity in fd_entity.virtual_entities() if
                                  fdvir_entity.dxftype() == "ARC"]

                    lst_fd.extend(lst_radius)

                arc_dict = dict()
                arc_dict["FIRE_DRIVEWAY_ID"] = fd_id
                arc_dict["FIRE_DRIVEWAY_LABEL"] = fd_data[0]
                arc_dict["FIRE_DRIVEWAY_WIDTH"] = str(fdrive_width)
                arc_dict[f"FIRE_DRIVEWAY_RADIUS1"] = "0.0"
                arc_dict[f"FIRE_DRIVEWAY_RADIUS2"] = "0.0"

                fdr_count = 1
                for fd_r in fd_radius:
                    arc_dict[f"FIRE_DRIVEWAY_RADIUS{fdr_count}"] = str(fd_r)
                    fdr_count += 1

                # arc_dict[f"FIRE_DRIVEWAY_RADIUS_FROM_CENTER_LINE1"] = "0.0"
                # arc_dict[f"FIRE_DRIVEWAY_RADIUS_FROM_CENTER_LINE2"] = "0.0"
                if len(lst_fd) >= 2:
                    fdcr_count = 1
                    for fdc_r in lst_fd:
                        arc_dict[f"FIRE_DRIVEWAY_RADIUS_FROM_CENTER_LINE{fdcr_count}"] = str(fdc_r)
                        fdcr_count += 1

                elif len(lst_fd) == 1:
                    arc_dict[f"FIRE_DRIVEWAY_RADIUS_FROM_CENTER_LINE1"] = str(lst_fd[0])
                    arc_dict[f"FIRE_DRIVEWAY_RADIUS_FROM_CENTER_LINE2"] = str(0.0)

                else:
                    arc_dict[f"FIRE_DRIVEWAY_RADIUS_FROM_CENTER_LINE1"] = str(0.0)
                    arc_dict[f"FIRE_DRIVEWAY_RADIUS_FROM_CENTER_LINE2"] = str(0.0)

                lst_fd_data.append(arc_dict)

        return lst_fd_data

    def get_fire_buildings_data(self):

        returnResponse = dict()
        ErrorMessage = []
        returnValueList = []
        sprinkler_data = []
        Travel_DistanceData = []
        FireFightingInstallationData = []
        HeaderPipe_Data = []
        FirePipeData = []
        FireDoor_Data = []
        Compartmentation_Data = []
        FireTowerData = []
        FireCommandData = []
        FireGateData=[]
        StairCase_Data = []
        FireWall_Data = []
        FireShaft_Data = []
        AccessoryUse_Data = []
        FireFightingPumps_Data = []

        list_of_lobbies = []
        fire_cmdc = []
        manhole_pumphouse = []
        comparts_data = []
        refugearea_data = []
        list_of_podium_height = []
        list_of_dead_end_corriedor=[]
        list_stair_bifurcated=[]
        list_bbua_data=[]
        list_wrdc_data=[]
        list_prop_perimeter_data=[]
        list_tfr_staircase_data=[]
        list_SCaseOverlappingData=[]
        list_lift_stair_data=[]
        list_fd_inout = []
        list_fire_wall = []
        list_fire_Door = []
        list_st_pump_room = []
        list_radius_fdriveway = []
        Staircase_exception = []
        lift_door = []
        FireWall_Contain_Data = []
        FireWall_Hatch_Data = []
        list_firetower_data = []
        Refuse_chutes_data = []
        P_shaft_data = []
        st_lift = []
        list_stair_bifurcated_fd = []
        FireTower_touches_inter_Pump = []
        FD_To_Staircase_and_Lobby = []

        try:

            logging.info(f"Processing  Building data...")
            step49_start = time.perf_counter()
            BuildingDict = self.BuildingLayerDict(self.BuildingLayer)
            logging.info(f"Processed Building data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing  Floor data...")
            step49_start = time.perf_counter()
            FloorDict = self.FloorLayerDict(self.FloorLayer)
            logging.info(f"Processed Floor data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing  Fire Gate Height data...")
            step49_start = time.perf_counter()
            GateDictData = self.FireGateLayerData(self.FireGateLayer)
            FireGateData.extend(self.FGateHeightLength_Depth(GateDictData, self.FiregateHeight))
            logging.info(f"Processed Fire Gate Height data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing  Fire Wall data...")
            step49_start = time.perf_counter()
            FirewallDict = self.Fire_wall_Dict(self.Fire_wall)
            Firewall_Hatch_Dict = self.Fire_wall_Hatch_Dict(self.Fire_wall)
            logging.info(f"Processed Fire Wall data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing  Fire Door data...")
            step49_start = time.perf_counter()
            FireDoorDict = self.FireDoorDict(self.FireDoor)
            logging.info(f"Processed Fire Door data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Lift data...")
            step49_start = time.perf_counter()
            LiftDict = self.LiftLayerDict(self.lift)
            logging.info(f"Processed Lift data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Lift Door data...")
            step49_start = time.perf_counter()
            LiftDoorDict = self.LiftDoorLayerDict(self.liftdoor)
            logging.info(f"Processed Lift Door data {time.perf_counter() - step49_start:.2f} sec.")

            (FireFigthingingInstallationDict, FireFigthingingInstallationDict1,
             FFI_DictSitePlan) = self._ffi_layer_dicts(self.firefittingInstallation)

            logging.info(f"Processing Parking  data...")
            step49_start = time.perf_counter()
            ParkingDict = self.ParkingLayerData(self.cp_parking)
            logging.info(f"Processed Parking data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Parking  data...")
            step49_start = time.perf_counter()
            layerDictData = self.List_OF_layers_Data(self.multiple_layerentities)

            stair_in_resi_comm_ind_spe_terr = self.staircase_inside_resi_comm_ind_sep_terr_Bua(self.resi_comm_ind_spe_terr_bua_Layer)
            stair_in_poduim_parking= self.staircase_inside_podium_parking(self.podium_parking_Layer)

            logging.info(f"Processed Parking data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Refuge Area  data...")
            step49_start = time.perf_counter()
            RefugeAreaDict = self.RefugeAreaDict(self.RefugeArea)
            logging.info(f"Processed Refuge Area data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Railing  data...")
            step49_start = time.perf_counter()
            RaillingDict=self.RaillingLayerDict(self.RefugeArea)
            logging.info(f"Processed Railing data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Compartmentation data...")
            step49_start = time.perf_counter()
            CompartmentationDict = self.CompartmentationLayerDict(self.compartmentation)
            logging.info(f"Processed Compartmentation data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing StairCase data...")
            step49_start = time.perf_counter()
            StairCaseDict = self.StairCaseLayerDict(self.staircase)
            StairCaseDictPump = self.StairCaseLayerDict_PUMP(self.staircase)

            logging.info(f"Processed StairCase data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing FireTower  data...")
            step49_start = time.perf_counter()
            FireTowerDict = self.FireTowerLayerDict(self.FireTower)
            logging.info(f"Processed FireTower data {time.perf_counter() - step49_start:.2f} sec.")


            logging.info(f"Processing AccessoryUse data...")
            step49_start = time.perf_counter()
            AccessoryUseDict = self.AccessoryUseLayerDict(self.AccessoryUse_Data)
            logging.info(f"Processed AccessoryUse data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Pumphouse data...")
            step49_start = time.perf_counter()
            Pumphouse_data = self.PumpHouseDict(self.AccessoryUse_Data)
            logging.info(f"Processed Pumphouse data {time.perf_counter() - step49_start:.2f} sec.")

            # logging.info(f"Processing Lobby data...")
            # step49_start = time.perf_counter()
            # LobbyDictData = self.LobbyDict(self.AccessoryUse_Data)
            # logging.info(f"Processed Lobby data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Lobby data...")
            step49_start = time.perf_counter()
            LobbyDictData = self.LobbyDict(self.AccessoryUse_Data)
            logging.info(f"Processed Lobby data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing StairCase, Room,AccessoryUse,Fire Tower Data...")
            step49_start = time.perf_counter()
            Multiple_layer_dict = [StairCaseDict,AccessoryUseDict,FireTowerDict]
            logging.info(f"Processed StairCase, Room,AccessoryUse,Fire Tower data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Refuge Area Poly data...")
            step49_start = time.perf_counter()
            FireCommandDict = self.FireCommandLayerDict(self.FireCommand)
            logging.info(f"Processed Refuge Area data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing FFI Data ...")
            step49_start = time.perf_counter()
            ffi_index = _FFIDataIndex()
            firefightingdict, firefightingdict1 = self._firefighting_dicts(
                self.firefittingInstallation, block_texts=ffi_index.installation_texts)

            logging.info(f"Processed FFI Data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing FireShaft Data ...")
            step491_start = time.perf_counter()
            FireShaftDict = self.FireShaftLayerDict(self.Fire_Shaft)
            logging.info(f"Processed FireShaft Data {time.perf_counter() - step491_start:.2f} sec.")

            logging.info(f"Processing FloorInSection Data ...")
            step492_start = time.perf_counter()
            FISDict=self.extract_label_in_polygon(self.FloorInSectionEntities,"_FloorInSection")
            logging.info(f"Processed FloorInSection Data {time.perf_counter() - step492_start:.2f} sec.")
            # SEDict=self.extract_label_in_polygon(self.SectionEntities,"_Section")
            # GLDict=self.extract_label_in_polygonForGL(self.GLEntities,"_GroundLevel")

            logging.info(f"Processing FireDriveway Data ...")
            step493_start = time.perf_counter()
            FireDrivewayDict = self.FireDrivewayLayerDict(self.FireDrivewayEntities)
            logging.info(f"Processed FireDriveway Data {time.perf_counter() - step493_start:.2f} sec.")

            logging.info(f"Processing SitePlan Data ...")
            step494_start = time.perf_counter()
            SitePlanDict = self.extract_label_in_polygon(self.SitePlanDataEntities, "_SitePlan")
            logging.info(f"Processed SitePlan Data {time.perf_counter() - step494_start:.2f} sec.")

            logging.info(f"Processing ProposedWork Data ...")
            step495_start = time.perf_counter()
            ProposedWorkDict = self.PropWorkDict(self.ProposedWorkEntities)
            logging.info(f"Processed ProposedWork Data {time.perf_counter() - step495_start:.2f} sec.")

            # ErrorMessage.extend(self.FFIOverlapping_Blk_to_Blk(self.Insert_block, self.firefittingInstallation))

            logging.info(f"Processing BuildingFloor Data ...")
            step496_start = time.perf_counter()
            BuildingFloorData = self.BuildingContansFloor(BuildingDict,FloorDict)
            logging.info(f"Processed BuildingFloor Data {time.perf_counter() - step496_start:.2f} sec.")

            filter_parkingDict= {key:value for key,value in ParkingDict.items() if value[1].lower().strip()=='parking'}

            FireFightingInstallationData.extend(self.FFI_InsideSitePlan_Data(SitePlanDict,FFI_DictSitePlan))

            logging.info(f"Processing ProposedWork in SitePlan Data ...")
            step497_start = time.perf_counter()
            sp_ls_propwork = self.st_plan_set_propwork(SitePlanDict, ProposedWorkDict)
            logging.info(f"Processed ProposedWork in SitePlan Data {time.perf_counter() - step497_start:.2f} sec.")


            logging.info(f"Processing FireDriveway in SitePlan Data ...")
            step498_start = time.perf_counter()
            sp_ls_fdway = self.st_plan_set_fdway(SitePlanDict, FireDrivewayDict)
            logging.info(f"Processed FireDriveway in SitePlan Data {time.perf_counter() - step498_start:.2f} sec.")


            logging.info(f"Processing manhole,jetfan,etc  Data ...")
            step499_start = time.perf_counter()
            manhole_datax=self.filter_fans(firefightingdict1, "manhole")
            jetfan_datax=self.filter_fans(firefightingdict1, "jet")
            exhaustfan_datax=self.filter_fans(firefightingdict1, "ceilingsuspended")
            airfan_datax=self.filter_fans(firefightingdict1, "freshair")
            logging.info(f"Processed manhole,jetfan,etc Data {time.perf_counter() - step499_start:.2f} sec.")

            logging.info(f"Processing  staircase Data ...")
            step4910_start = time.perf_counter()
            stair_data=self.staircase_layer(self.staircase)
            logging.info(f"Processed staircase Data {time.perf_counter() - step4910_start:.2f} sec.")

            logging.info(f"Processing  Passage Data ...")
            step4911_start = time.perf_counter()
            passage_data=self.passage_layer(self.PassageEntities)
            logging.info(f"Processed Passage Data {time.perf_counter() - step4911_start:.2f} sec.")

            logging.info(f"Processing  staircase Bifurcated Data ...")
            step4912_start = time.perf_counter()
            stair_bifurcated_data=self.stair_bifurcated(self.staircase)
            stair_bifurcated_fd_data=self.stair_bifurcated_firedoor(self.staircase)
            logging.info(f"Processed staircase Bifurcated Data {time.perf_counter() - step4912_start:.2f} sec.")

            logging.info(f"Processing BlockBUA Data ...")
            step4913_start = time.perf_counter()
            block_bua_data=self.label_In_polygon_dict(self.BlockBUAEntities)
            logging.info(f"Processed BlockBUA Data {time.perf_counter() - step4913_start:.2f} sec.")

            logging.info(f"Processing Ventilation Data ...")
            step4914_start = time.perf_counter()
            venti_data=self.label_In_polygon_dict(self.VentilationEntities)
            logging.info(f"Processed Ventilation Data {time.perf_counter() - step4914_start:.2f} sec.")

            logging.info(f"Processing SlabVoid Data ...")
            step4915_start = time.perf_counter()
            void_data=self.label_In_polygon_dict(self.VoidEntities)
            logging.info(f"Processed SlabVoid Data {time.perf_counter() - step4915_start:.2f} sec.")

            logging.info(f"Processing Accessory Data ...")
            step4916_start = time.perf_counter()
            accossory_data=self.label_In_polygon_dict(self.AccessoryEntities)
            logging.info(f"Processed Accessory Data {time.perf_counter() - step4916_start:.2f} sec.")

            logging.info(f"Processing staircase Data ...")
            step4917_start = time.perf_counter()
            staircase_data=self.label_In_polygon_dict(self.staircase)
            logging.info(f"Processed staircase Data {time.perf_counter() - step4917_start:.2f} sec.")

            logging.info(f"Processing lift Data ...")
            step4918_start = time.perf_counter()
            lift_data=self.label_In_polygon_dict(self.lift)
            logging.info(f"Processed lift Data {time.perf_counter() - step4918_start:.2f} sec.")

            logging.info(f"Processing DoubleHeight Data ...")
            step4919_start = time.perf_counter()
            DoubleHeight_data=self.label_In_polygon_dict(self.DoubleHeight)
            logging.info(f"Processed DoubleHeight Data {time.perf_counter() - step4919_start:.2f} sec.")

            logging.info(f"Processing firefittingInstallation Data ...")
            step4920_start = time.perf_counter()
            firefittingInstallation_data=self.label_In_polygon_dict(self.firefittingInstallation)
            logging.info(f"Processed firefittingInstallation Data {time.perf_counter() - step4920_start:.2f} sec.")

            logging.info(f"Processing Matching building label with ProposedWork Data ...")
            step4921_start = time.perf_counter()
            matched_blkbua_data=self.blockbua_match_prop(block_bua_data,ProposedWorkDict)

            logging.info(f"Processed Matching building label with ProposedWork Data {time.perf_counter() - step4921_start:.2f} sec.")
            tfr_stair_data=self.staircase_tfr_dict(self.staircase)
            # stair_exc = self.staircase_exc(self.staircase)
            floorinsection_data=self.FloorInSection_dict(self.FloorInSectionEntities)

            logging.info(f"Processing StairCaseBlock Data ...")
            step4922_start = time.perf_counter()
            StairCaseBlockData = self.StairCaseLayerBlockDataDict(self.StairCaseBlock)
            logging.info(f"Processed StairCaseBlock Data {time.perf_counter() - step4922_start:.2f} sec.")

            logging.info(f"Processing FireDoorBlock Data ...")
            step4923_start = time.perf_counter()
            FireDoorBlockDict = self.FireDoorBlockLayerDict(self.FireDoor)
            logging.info(f"Processed FireDoorBlock Data {time.perf_counter() - step4923_start:.2f} sec.")

            logging.info(f"Processing Commerical BUA Data ...")
            step4924_start = time.perf_counter()
            CommbuaDict = self.commbuaLayer_dict(self.commbuaLayer)
            logging.info(f"Processed Commerical BUA Data {time.perf_counter() - step4924_start:.2f} sec.")

            logging.info(f"Processing Residential  BUA Data ...")
            step4925_start = time.perf_counter()
            ResibuaDict = self.resibuaLayer_dict(self.resibuaLayer)
            logging.info(f"Processed Residential BUA Data {time.perf_counter() - step4925_start:.2f} sec.")

            logging.info(f"Processing Industrial  BUA Data ...")
            step4926_start = time.perf_counter()
            IndbuaDict = self.indbuaLayer_dict(self.indbuaLayer)
            logging.info(f"Processed Industrial BUA Data {time.perf_counter() - step4926_start:.2f} sec.")

            logging.info(f"Processing Special  BUA Data ...")
            step4927_start = time.perf_counter()
            SpeubuaDict = self.speubuaLayer_dict(self.speubuaLayer)
            logging.info(f"Processed Special BUA Data {time.perf_counter() - step4927_start:.2f} sec.")

            logging.info(f"Processing Balcony Data ...")
            step4928_start = time.perf_counter()
            BalconyDict = self.balconylayer_dict(self.BalconyLayer)
            logging.info(f"Processed Balcony Data {time.perf_counter() - step4928_start:.2f} sec.")

            logging.info(f"Processing FireDoor Opening Data ...")
            step4929_start = time.perf_counter()
            fdopening_data = self.firedoorLayer_dict(self.FireDoor)
            logging.info(f"Processed FireDoor Opening Data {time.perf_counter() - step4929_start:.2f} sec.")

            # stair_dict = self.staircaseLayer_d(self.staircase)
            logging.info(f"Processing FireWall Data ...")
            step4930_start = time.perf_counter()
            firewall_data = self.fire_wall_layer(self.FireWallEntities)
            logging.info(f"Processed FireWall Data {time.perf_counter() - step4930_start:.2f} sec.")

            logging.info(f"Processing Terrace Data ...")
            step4931_start = time.perf_counter()
            TerraceDict = self.terraceLayer_dict(self.terraceLayer)
            logging.info(f"Processed Terrace Data {time.perf_counter() - step4931_start:.2f} sec.")

            logging.info(f"Processing Staircase in Pumproom Data ...")
            step4932_start = time.perf_counter()
            Staircase_pumproom_dict = self.StairCase_pump_layer_dict(self.staircase)
            logging.info(f"Processed Staircase in Pumproom Data {time.perf_counter() - step4932_start:.2f} sec.")


            logging.info(f"Processing  Room data...")
            step49_start = time.perf_counter()
            RoomDict = self.RoomLayerDict(self.Room_layer)
            # print("==",RoomDict)
            logging.info(f"Processed Room data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Door data...")
            step49_start = time.perf_counter()
            DoorDict = self.DoorLayerDict(self.Door_layer)
            logging.info(f"Processed  Door data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Window data...")
            step49_start = time.perf_counter()
            WindowDict = self.WindowLayerDict(self.window_layer)
            logging.info(f"Processed  Window data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Plot data...")
            step50_start = time.perf_counter()
            PlotDict = self.PlotLayerDict(self.plot_layer)
            logging.info(f"Processed Plot data {time.perf_counter() -step50_start:.2f} sec.")


            # FloorNameTouchesGL = self.CheckFloorTouchesWithPilnth(SEDict,FISDict,GLDict)

            ffp_index = _FireFightingPumpIndex(FireFigthingingInstallationDict, AccessoryUseDict)
            intermediate_index = _IntermediatePumpIndex()
            pump_room_index = _PumpRoomIndex()
            td_index = _TravelDistanceIndex(self.travel_distance)
            sprinkler_layers = {}
            overlap_index = _FFIDataIndex()
            for FloorData in BuildingFloorData:

                if "typical" in FloorData[3].lower().replace(" ",""):

                    typical_floor_name = self.determineFloorNumbers(FloorData[3])


                    floor_fbdata=FBFloor(FloorData[0],FloorData[1],FloorData[2],FloorData[3],FloorData[4],FloorData[5],filter_parkingDict,
                                         TerraceDict,layerDictData,FireFigthingingInstallationDict1,self.firefittingInstallation,
                                         self.HeaderPipe,self.FirePipeEntities,td_index,FireDoorDict,Multiple_layer_dict,CompartmentationDict,
                                         AccessoryUseDict,ParkingDict,FireTowerDict,StairCaseDict,LiftDict,FirewallDict,self.sprinkler,FireCommandDict
                                         ,FireShaftDict,ffp_index,matched_blkbua_data,venti_data,void_data,accossory_data,staircase_data,
                                         lift_data,firefittingInstallation_data,DoubleHeight_data
                                         ,stair_in_resi_comm_ind_spe_terr ,stair_in_poduim_parking,LiftDoorDict,RoomDict,DoorDict,
                                         sprinkler_layers=sprinkler_layers, ffi_index=ffi_index)

                    fire_data=floor_fbdata.get_fb_data()
                    sp_data = self.expand_floor_label(fire_data.get("sprinkler_data",[]),typical_floor_name)
                    td_data=self.expand_floor_label(fire_data.get("td_data",[]),typical_floor_name)
                    ffi_data=self.expand_floor_label(fire_data.get("ffi_data",[]),typical_floor_name)
                    hp_data=self.expand_floor_label(fire_data.get("hp_data",[]),typical_floor_name)
                    fp_data=self.expand_floor_label(fire_data.get("fp_data",[]),typical_floor_name)
                    fd_data=self.expand_floor_label(fire_data.get("fd_data",[]),typical_floor_name,"FLOOR_LABEL")
                    compart_data=self.expand_floor_label(fire_data.get("compart_data",[]),typical_floor_name,"FLOOR_LABEL")
                    ft_data=self.expand_floor_label(fire_data.get("ft_data",[]),typical_floor_name,"FLOOR_LABEL")
                    fc_data=self.expand_floor_label(fire_data.get("fc_data",[]),typical_floor_name,"FLOOR_LABEL")
                    st_data=self.expand_floor_label(fire_data.get("st_data",[]),typical_floor_name,"FLOOR_LABEL")
                    fw_data=self.expand_floor_label(fire_data.get("fw_data",[]),typical_floor_name,)
                    fs_data=self.expand_floor_label(fire_data.get("fs_data",[]),typical_floor_name,"FLOOR_LABEL")
                    ause_data=self.expand_floor_label(fire_data.get("ause_data",[]),typical_floor_name,"FLOOR_LABEL")
                    ffp_data=self.expand_floor_label(fire_data.get("ffp_data",[]),typical_floor_name,"FLOOR_LABEL")
                    lift_d_data = self.expand_floor_label(fire_data.get("lift_d_data", []), typical_floor_name,"FLOOR_LABEL")
                    bbua_data=self.expand_floor_label(fire_data.get("bbua_data",[]),typical_floor_name,"FLOOR_LABEL")

                    if sp_data:
                        sprinkler_data.extend(sp_data)
                    if td_data:
                        Travel_DistanceData.extend(td_data)
                    if ffi_data:
                        FireFightingInstallationData.extend(ffi_data)
                    if hp_data:
                        HeaderPipe_Data.extend(hp_data)
                    if fp_data:
                        FirePipeData.extend(fp_data)
                    if fd_data:
                        FireDoor_Data.extend(fd_data)
                    if compart_data:
                        Compartmentation_Data.extend(compart_data)
                    if ft_data:
                        FireTowerData.extend(ft_data)
                    if fc_data:
                        FireCommandData.extend(fc_data)
                    if st_data:
                        StairCase_Data.extend(st_data)
                    if fw_data:
                        FireWall_Data.extend(fw_data)
                    if fs_data:
                        FireShaft_Data.extend(fs_data)
                    if ause_data:
                        AccessoryUse_Data.extend(ause_data)
                    if ffp_data:
                        FireFightingPumps_Data.extend(ffp_data)
                    if lift_d_data:
                        lift_door.extend(lift_d_data)
                    if bbua_data:
                        list_bbua_data.extend(bbua_data)

                    exists_floor_fbdata=ExistingFBFloor(FloorData[0],FloorData[1],FloorData[2],
                                                               FloorData[3],FloorData[4],FireTowerDict,StairCaseDict,
                                                               LiftDict,AccessoryUseDict,FireShaftDict,FireDoorDict,FireCommandDict,
                                                               CompartmentationDict,firefightingdict,Pumphouse_data,manhole_datax,
                                                               jetfan_datax,exhaustfan_datax,airfan_datax,self.ResiBuaCircleEntities,
                                                               self.FloorCircleEntities,sp_ls_propwork,sp_ls_fdway,RefugeAreaDict,RaillingDict,Staircase_pumproom_dict,fdopening_data,passage_data, spatial_index=ffi_index)

                    fire_exists_data=exists_floor_fbdata.get_fire_existing_data()

                    list_of_lobbies.extend(self.expand_floor_label(fire_exists_data.get("FireTower",[]),typical_floor_name,"FLOOR_LABEl"))
                    fire_cmdc.extend(self.expand_floor_label(fire_exists_data.get("FCMD", []),typical_floor_name,"FLOOR_LABEL"))
                    manhole_pumphouse.extend(self.expand_floor_label(fire_exists_data.get("PumpHouseManhole",[]),typical_floor_name,"FLOOR_LABEl"))
                    comparts_data.extend(self.expand_floor_label(fire_exists_data.get("Compartmentation",[]),typical_floor_name,"FLOOR_LABEL"))
                    refugearea_data.extend(self.expand_floor_label(fire_exists_data.get("RefugeArea",[]),typical_floor_name,"FLOOR_LABEL"))

                    logging.info(f"Processing Dead And corridor Data in {FloorData[3]} for {FloorData[1]} ...")
                    step49_start = time.perf_counter()
                    td_dc_data=TD_and_DC(FloorData[0],FloorData[1],FloorData[2],FloorData[3],FloorData[4],StairCaseDict,passage_data,FireTowerDict,FireDoorDict,LobbyDictData, spatial_index=ffi_index)
                    get_dc_data=td_dc_data.get_dc()
                    if get_dc_data:
                        list_of_dead_end_corriedor.extend(self.expand_floor_label(get_dc_data,typical_floor_name,"FLOOR_LABEL"))
                    logging.info(f"Processed Dead And corridor Data {time.perf_counter() - step49_start:.2f} sec.")

                    logging.info(f"Processing StairCase Bifurcation Data in {FloorData[3]} for {FloorData[1]} ...")
                    step49_start = time.perf_counter()
                    if stair_bifurcated_data:
                        stair_bifurcated_obj=StaircaseBifurcated(FloorData[0],FloorData[1],FloorData[2],FloorData[3],FloorData[4],stair_bifurcated_data,FireDoorDict,stair_bifurcated_fd_data, spatial_index=ffi_index)
                        get_stair_bifurcated_data=stair_bifurcated_obj.get_stair_bifurcated()
                        if get_stair_bifurcated_data:
                            list_stair_bifurcated.extend(self.expand_floor_label(get_stair_bifurcated_data,typical_floor_name,"FLOOR_LABEL"))

                    logging.info(f"Processed StairCase Bifurcation Data {time.perf_counter() - step49_start:.2f} sec.")

                    logging.info(f"Processing Lift StairCase Info Data in {FloorData[3]} for {FloorData[1]} ...")
                    step49_start = time.perf_counter()
                    if (StairCaseDict or LiftDict) and any([ParkingDict,CommbuaDict,filter_parkingDict,ResibuaDict,IndbuaDict,SpeubuaDict]):
                        liftstair_obj = check_lift_stair_data(FloorData[0], FloorData[1], FloorData[2],
                                                               FloorData[3], FloorData[4], StairCaseDict, LiftDict,
                                                               CommbuaDict, filter_parkingDict,
                                                               ResibuaDict, IndbuaDict, SpeubuaDict, BalconyDict, spatial_index=ffi_index)
                        liftstair_data = liftstair_obj.check_lift_stair()
                        if liftstair_data:
                            list_lift_stair_data.extend(self.expand_floor_label(liftstair_data,typical_floor_name))
                    logging.info(f"Processed Lift StairCase Info Data {time.perf_counter() - step49_start:.2f} sec.")

                else:

                    floor_fbdata = FBFloor(FloorData[0], FloorData[1], FloorData[2], FloorData[3], FloorData[4],
                                           FloorData[5], filter_parkingDict,TerraceDict,
                                           layerDictData, FireFigthingingInstallationDict1,
                                           self.firefittingInstallation,
                                           self.HeaderPipe, self.FirePipeEntities, td_index, FireDoorDict,
                                           Multiple_layer_dict, CompartmentationDict,
                                           AccessoryUseDict, ParkingDict, FireTowerDict, StairCaseDict, LiftDict,
                                           FirewallDict, self.sprinkler, FireCommandDict,
                                           FireShaftDict, ffp_index, matched_blkbua_data,venti_data,void_data,accossory_data,staircase_data,
                                           lift_data,firefittingInstallation_data,DoubleHeight_data,
                                           stair_in_resi_comm_ind_spe_terr ,stair_in_poduim_parking,LiftDoorDict,RoomDict,DoorDict,
                                           sprinkler_layers=sprinkler_layers, ffi_index=ffi_index)

                    fire_data = floor_fbdata.get_fb_data()
                    sp_data = fire_data.get("sprinkler_data")
                    td_data = fire_data.get("td_data")
                    ffi_data = fire_data.get("ffi_data")
                    hp_data = fire_data.get("hp_data")
                    fp_data = fire_data.get("fp_data")
                    fd_data = fire_data.get("fd_data")
                    compart_data = fire_data.get("compart_data")
                    ft_data = fire_data.get("ft_data")
                    fc_data = fire_data.get("fc_data")
                    st_data = fire_data.get("st_data")
                    fw_data = fire_data.get("fw_data")
                    fs_data = fire_data.get("fs_data")
                    ause_data = fire_data.get("ause_data")
                    ffp_data = fire_data.get("ffp_data")
                    lift_d_data = fire_data.get("lift_d_data")
                    bbua_data = fire_data.get("bbua_data")

                    if sp_data:
                        sprinkler_data.extend(sp_data)
                    if td_data:
                        Travel_DistanceData.extend(td_data)
                    if ffi_data:
                        FireFightingInstallationData.extend(ffi_data)
                    if hp_data:
                        HeaderPipe_Data.extend(hp_data)
                    if fp_data:
                        FirePipeData.extend(fp_data)
                    if fd_data:
                        FireDoor_Data.extend(fd_data)
                    if compart_data:
                        Compartmentation_Data.extend(compart_data)
                    if ft_data:
                        FireTowerData.extend(ft_data)
                    if fc_data:
                        FireCommandData.extend(fc_data)
                    if st_data:
                        StairCase_Data.extend(st_data)
                    if fw_data:
                        FireWall_Data.extend(fw_data)
                    if fs_data:
                        FireShaft_Data.extend(fs_data)
                    if ause_data:
                        AccessoryUse_Data.extend(ause_data)
                    if ffp_data:
                        FireFightingPumps_Data.extend(ffp_data)
                    if lift_d_data:
                        lift_door.extend(lift_d_data)
                    if bbua_data:
                        list_bbua_data.extend(bbua_data)

                    exists_floor_fbdata = ExistingFBFloor(FloorData[0], FloorData[1], FloorData[2],
                                                          FloorData[3], FloorData[4], FireTowerDict, StairCaseDict,
                                                          LiftDict, AccessoryUseDict, FireShaftDict, FireDoorDict,
                                                          FireCommandDict,
                                                          CompartmentationDict, firefightingdict, Pumphouse_data,
                                                          manhole_datax,
                                                          jetfan_datax, exhaustfan_datax, airfan_datax,
                                                          self.ResiBuaCircleEntities,
                                                          self.FloorCircleEntities, sp_ls_propwork, sp_ls_fdway,
                                                          RefugeAreaDict, RaillingDict,Staircase_pumproom_dict,fdopening_data,passage_data, spatial_index=ffi_index)

                    fire_exists_data = exists_floor_fbdata.get_fire_existing_data()

                    list_of_lobbies.extend(fire_exists_data.get("FireTower"))
                    fire_cmdc.extend(fire_exists_data.get("FCMD"))
                    manhole_pumphouse.extend(fire_exists_data.get("PumpHouseManhole"))
                    comparts_data.extend(fire_exists_data.get("Compartmentation"))
                    refugearea_data.extend(fire_exists_data.get("RefugeArea"))

                    logging.info(f"Processing Dead And corridor Data in {FloorData[3]} for {FloorData[1]} ...")
                    step49_start = time.perf_counter()

                    td_dc_data = TD_and_DC(FloorData[0], FloorData[1], FloorData[2],FloorData[3], FloorData[4], StairCaseDict, passage_data, FireTowerDict,FireDoorDict,LobbyDictData, spatial_index=ffi_index)
                    get_dc_data = td_dc_data.get_dc()
                    if get_dc_data:
                        list_of_dead_end_corriedor.extend(get_dc_data)
                    logging.info(f"Processed Dead And corridor Data {time.perf_counter() - step49_start:.2f} sec.")


                    logging.info(f"Processing StairCase Bifurcation Data in {FloorData[3]} for {FloorData[1]} ...")
                    step49_start = time.perf_counter()
                    if stair_bifurcated_data:

                        stair_bifurcated_obj = StaircaseBifurcated(FloorData[0], FloorData[1], FloorData[2],
                                                                   FloorData[3], FloorData[4], stair_bifurcated_data,FireDoorDict,stair_bifurcated_fd_data, spatial_index=ffi_index)

                        get_stair_bifurcated_data = stair_bifurcated_obj.get_stair_bifurcated()
                        get_stair_bifurcated_fd_data = stair_bifurcated_obj.get_stair_bifurcated_firedoor()

                        if get_stair_bifurcated_data:
                            list_stair_bifurcated.extend(get_stair_bifurcated_data)
                        if get_stair_bifurcated_fd_data:
                            list_stair_bifurcated_fd.extend(get_stair_bifurcated_fd_data)


                    logging.info(f"Processed StairCase Bifurcation Data {time.perf_counter() - step49_start:.2f} sec.")

                    logging.info(f"Processing Lift StairCase Info Data in {FloorData[0]} for {FloorData[1]} ...")
                    step49_start = time.perf_counter()
                    if (StairCaseDict or LiftDict) and any([ParkingDict, CommbuaDict, filter_parkingDict, ResibuaDict, IndbuaDict, SpeubuaDict]):
                        liftstair_obj = check_lift_stair_data(FloorData[0], FloorData[1], FloorData[2],
                                                              FloorData[3], FloorData[4], StairCaseDict, LiftDict,
                                                              CommbuaDict, filter_parkingDict,
                                                              ResibuaDict, IndbuaDict, SpeubuaDict, BalconyDict, spatial_index=ffi_index)

                        liftstair_data = liftstair_obj.check_lift_stair()
                        if liftstair_data:
                            list_lift_stair_data.extend(liftstair_data)
                    logging.info(f"Processed Lift StairCase Info Data {time.perf_counter() - step49_start:.2f} sec.")



                logging.info(f"Processing StairCase Details Data in {FloorData[0]} for {FloorData[1]} ...")
                step49_start = time.perf_counter()
                if tfr_stair_data and floorinsection_data:
                    tfr_stair_obj = check_stairacse_data(FloorData[0], FloorData[1], FloorData[2],
                                                         FloorData[3], FloorData[4], tfr_stair_data,
                                                         floorinsection_data, spatial_index=ffi_index)
                    tfr_stair_data1 = tfr_stair_obj.Check_staircase()
                    if tfr_stair_data1:
                        list_tfr_staircase_data.extend(tfr_stair_data1)

                #     Staircase_exc = tfr_stair_obj.Staircase_exception_data()
                #     if tfr_stair_data1:
                #         Staircase_exception.extend(Staircase_exc)

                logging.info(f"Processed StairCase Details Data {time.perf_counter() - step49_start:.2f} sec.")

                logging.info(f"Processing StairCase_Overlapping On Fire_Door Data in {FloorData[0]} for {FloorData[1]} ...")
                step49_start = time.perf_counter()
                if StairCaseDict and StairCaseBlockData and FireDoorBlockDict:
                    accessoryUse_obj = staircase_overlapping(FloorData[0], FloorData[1], FloorData[2], FloorData[3],
                                                             FloorData[4], StairCaseDict, StairCaseBlockData,
                                                             FireDoorBlockDict)
                    fired_data = accessoryUse_obj.get_Stairase_And_Fire_Door(overlap_index)
                    if fired_data:
                        list_SCaseOverlappingData.extend(fired_data)
                logging.info(f"Processed StairCase_Overlapping On Fire_Door Data {time.perf_counter() - step49_start:.2f} sec.")


                logging.info(f"Processing Fire door opening data in {FloorData[0]} for {FloorData[1]} ...")
                step50_start = time.perf_counter()
                if (fdopening_data):
                    fd_inout_obj = check_fd_inorout(FloorData[0], FloorData[1], FloorData[2],
                                                    FloorData[3], FloorData[4],fdopening_data, spatial_index=ffi_index)
                    fd_data = fd_inout_obj.Check_Firedoor()
                    if fd_data:
                        list_fd_inout.extend(fd_data)
                        # ErrorMessage.extend(fd_data[1])
                logging.info(f"Processed Fire door opening data {time.perf_counter() - step50_start:.2f} sec.")

                logging.info(f"Processing Staircase and lift inside FireWall data in {FloorData[0]} for {FloorData[1]} ...")
                step51_start = time.perf_counter()
                if firewall_data:
                    fwall_obj = LiftStairINFireWall(FloorData[0], FloorData[1], FloorData[2],
                                                    FloorData[3], FloorData[4], firewall_data, LiftDict, StairCaseDict,LobbyDictData,fdopening_data,FireDoorDict, spatial_index=ffi_index)
                    get_fwall_data = fwall_obj.get_lift_stair()
                    get_FDoor_data = fwall_obj.get_FDoor_FDOpening()
                    get_ST_Lift_data = fwall_obj.get_Staircase_Lift()

                    if get_fwall_data:
                        list_fire_wall.extend(get_fwall_data)
                    if get_FDoor_data:
                        list_fire_Door.extend(get_FDoor_data)
                    if get_ST_Lift_data:
                        st_lift.extend(get_ST_Lift_data)

                logging.info(f"Processed Staircase and lift inside FireWall data {time.perf_counter() - step51_start:.2f} sec.")

                logging.info(f"Processing Staircase in Pump Room data in {FloorData[0]} for {FloorData[1]} ...")
                step52_satrt = time.perf_counter()
                if AccessoryUseDict and StairCaseDict and FireFigthingingInstallationDict1:

                    accessoryUse_obj = FloorContainAccessoryUseAndSump(FloorData[0], FloorData[1], FloorData[2],
                                                                       FloorData[3],
                                                                       FloorData[4], AccessoryUseDict,
                                                                       StairCaseDictPump,
                                                                       FireFigthingingInstallationDict1,
                                                                       FirewallDict,FireTowerDict,StairCaseDict,FireDoorDict,passage_data,
                                                                       pump_room_index=pump_room_index)

                    get_stairacase_pump_sump_data = accessoryUse_obj.get_Staircase_Containment_then_Check_SumpPump()
                    if get_stairacase_pump_sump_data:
                        list_st_pump_room.extend(get_stairacase_pump_sump_data)
                logging.info(f"Processed Staircase in Pump Room Data {time.perf_counter() - step52_satrt:.2f} sec.")

                logging.info(f"Processing Fire Wall Inclosure Data  in {FloorData[0]} for {FloorData[1]} ...")
                step53_satrt = time.perf_counter()
                if FirewallDict and AccessoryUseDict and FireFigthingingInstallationDict:
                    Firewall_obj = FireWallContainData(FloorData[0], FloorData[1], FloorData[2],FloorData[3], FloorData[4],FirewallDict,AccessoryUseDict,
                                                       FireTowerDict,FireFigthingingInstallationDict,FireCommandDict,FireShaftDict,Firewall_Hatch_Dict,RoomDict, spatial_index=ffi_index)
                    FireWall_Contain_Data_1 = Firewall_obj.get_FireWall_Contains_Data()
                    if FireWall_Contain_Data_1:
                        FireWall_Contain_Data.extend(FireWall_Contain_Data_1)

                    FireWall_Hatch = Firewall_obj.get_FireWall_Hatch_Count()
                    if FireWall_Hatch:
                        FireWall_Hatch_Data.extend(FireWall_Hatch)
                logging.info(f"Processed Fire Wall Inclosure Data {time.perf_counter() - step53_satrt:.2f} sec.")

                logging.info(f"Processing Fire Tower Intermediate Pump  Data  in {FloorData[0]} for {FloorData[1]} ...")
                step53_satrt = time.perf_counter()
                if FirewallDict and FireTowerDict and FFI_DictSitePlan:
                    FirTower_obj = FireTower_IntermediatePump_Data(FloorData[0], FloorData[1], FloorData[2],FloorData[3], FloorData[4],
                                                                   FirewallDict,FireTowerDict,FireCommandDict,FFI_DictSitePlan,passage_data,FireDoorDict,LobbyDictData,
                                                                   intermediate_index=intermediate_index)
                    FireTower_touches_Pump = FirTower_obj.get_FireTower_Touches_Pump_Data()
                    if FireTower_touches_Pump:
                        FireTower_touches_inter_Pump.extend(FireTower_touches_Pump)
                logging.info(f"Processed Fire Tower Intermediate Pump Data {time.perf_counter() - step53_satrt:.2f} sec.")

                logging.info(f"Processing FireTower Checks Data in {FloorData[0]} for {FloorData[1]} ...")
                step50_start = time.perf_counter()
                if FireTowerDict and LobbyDictData and FFI_DictSitePlan:
                    firetower_obj = FireTowerChecks(FloorData[0], FloorData[1], FloorData[2],
                                                    FloorData[3], FloorData[4], FireTowerDict,
                                                    LobbyDictData, FFI_DictSitePlan, FireShaftDict, StairCaseDict,WindowDict, spatial_index=ffi_index)

                    FireTower_data = firetower_obj.get_firetower_data()
                    if FireTower_data:
                        list_firetower_data.extend(FireTower_data)

                    Pshaft_data = firetower_obj.get_staircase_pre_shaft()
                    if Pshaft_data:
                        P_shaft_data.extend(Pshaft_data)
                logging.info(f"Processed FireTower Checks Data {time.perf_counter() - step50_start:.2f} sec.")

                logging.info(f"Processing Refuse or Garbage chutes Data in {FloorData[0]} for {FloorData[1]} ...")
                step51_start = time.perf_counter()
                if FireTowerDict and LobbyDictData and FFI_DictSitePlan:
                    refuse_chutes_obj = Refuse_Chute_Checks(FloorData[0], FloorData[1], FloorData[2],
                                                            FloorData[3], FloorData[4], FireTowerDict,
                                                            FireDoorDict, StairCaseDict, FFI_DictSitePlan, spatial_index=ffi_index)

                    refuse_chutes = refuse_chutes_obj.get_refuse_chutes_data()
                    if refuse_chutes:
                        Refuse_chutes_data.extend(refuse_chutes)
                logging.info(f"Processed Refuse or Garbage chutes Data {time.perf_counter() - step51_start:.2f} sec.")

                logging.info(f"Processing Fire Door Requre to Lobby And Staircase  Data in {FloorData[0]} for {FloorData[1]} ...")
                step51_start = time.perf_counter()
                if FireDoorDict and StairCaseDict and LobbyDictData and LiftDict:
                    fd_to_lobby_stair_obj = Fire_Door_To_Staricase_Lobby(FloorData[0], FloorData[1], FloorData[2],
                                                            FloorData[3], FloorData[4],LobbyDictData,
                                                            FireDoorDict, StairCaseDict,LiftDict,passage_data, spatial_index=ffi_index)

                    fd_to_lobby_stair = fd_to_lobby_stair_obj.get_fd_entrance_lobby_stair_data()
                    if fd_to_lobby_stair:
                        FD_To_Staircase_and_Lobby.extend(fd_to_lobby_stair)
                logging.info(f"Processed Fire Door Requre to Lobby And Staircase Data {time.perf_counter() - step51_start:.2f} sec.")

            logging.info(f"Processing Proposed_Work Perimeter Data ...")
            step49_start = time.perf_counter()
            perimeter_prop_data=self.perimeter_propwork(ProposedWorkDict)
            if perimeter_prop_data:
                list_prop_perimeter_data.extend(perimeter_prop_data)
            logging.info(f"Processed Proposed_Work Perimeter Data {time.perf_counter() - step49_start:.2f} sec.")

            logging.info(f"Processing Wet_Riser and Down_Comer Data ...")
            step49_start = time.perf_counter()
            wrdc_obj=WR_AND_DC(BuildingFloorData,self.firefittingInstallation)
            wr_dc_data=wrdc_obj.get_wrdc()
            if wr_dc_data:
                list_wrdc_data.extend(wr_dc_data)
            logging.info(f"Processed Wet_Riser and Down_Comer Data {time.perf_counter() - step49_start:.2f} sec.")

            for building_id, building_data in BuildingDict.items():
                logging.info(f"Processing Podium Height Data ...")
                step49_start = time.perf_counter()
                podium_height = self.process_podium_height(building_data[1], FISDict)

                logging.info(f"Processed Podium Height Data {time.perf_counter() - step49_start:.2f} sec.")

                pdict = dict()
                pdict["BLDG_ID"] = building_id
                pdict["BLDG_LABEL"] = building_data[0]
                pdict["HEIGHT"] = round(podium_height, 2)

                list_of_podium_height.append(pdict)
            FireDrivewayARC = self.fire_drive_radius(FireDrivewayDict,PlotDict)
            list_radius_fdriveway.extend(FireDrivewayARC)

        except Exception:
            logging.error(traceback.print_exc())

        returnValueList.append({
            'SPRINKLER_DATA' : sprinkler_data,  # SPRINKLER LAYER DATA
            'TRAVELDISTANCE_DATA' : Travel_DistanceData, # TRAVEL DISTANCE DATA
            'HEADERPIPE_DATA' : HeaderPipe_Data,   # HEADER PIPE DATA
            'FIREPIPE_DATA' : FirePipeData,     #FIRE PIPE DATA
            'FIRE_FIGHTING_DATA' : FireFightingInstallationData,  # FIRE FIGHTING DATA
            'FIRE_DOOR_DATA' : FireDoor_Data,   # FIRE DOOR DATA
            'COMPARTMENTATION_DATA' : Compartmentation_Data,  # COMPARTMENTATION DATA
            'FIRE_TOWER_DATA' : FireTowerData, # FIRE TOWER DATA
            'FIRE_COMMAND_DATA' : FireCommandData,  # FIRE COMMAND CENTER DATA
            "FIRE_WALL_DATA" : FireWall_Data,  # FIRE WALL DATA
            "STAIRCASE_DATA" : StairCase_Data, #STAIRCASE DATA
            "FIRE_GATE_DATA" : FireGateData, # FIRE_GATE DATA
            "FIRE_SHAFT_DATA" : FireShaft_Data,  # FIRE_SHAFT DATA
            "ACCESSORYUSE_PUMP_AND_TANK_DATA" : AccessoryUse_Data, # ACCESSORYUSE PUMP AND TANK DATA
            "FIRE_FIGHTING_PUMP_DATA": FireFightingPumps_Data,  # FIRE_FIGHTING_PUMP_DATA
            "FIRE_TOWER_EXISTS_DATA":list_of_lobbies,
            "FIRE_CMDC_EXISTS_DATA": fire_cmdc,
            "COMPARTMENTATION_EXIST_FANS":comparts_data,
            "PUMPHOUSE_MANHOLE_DATA":manhole_pumphouse,
            "PODIUM_HEIGHT":list_of_podium_height,
            "REFUGE_AREA_DRIVEWAY_DATA":refugearea_data,
            "DEAD_END_CORRIDOR_DATA":list_of_dead_end_corriedor,
            "STAIRCASE_BIFURCATED_DATA":list_stair_bifurcated,
            "BLOCK_BUA_ZONE":list_bbua_data,
            "WRDC_DATA": list_wrdc_data,
            "PROPWORK_PERIMETER_DATA":list_prop_perimeter_data,
            "STAIR_CASE_DETAILS":list_tfr_staircase_data,
            "OVERLAPPING_STAIRCASE_TO_FIRE_DOOR":list_SCaseOverlappingData,
            "LIFT_STAIRS_INFO_NEW":list_lift_stair_data,
            "OPENING_FIREDOOR_DATA": list_fd_inout,
            "STAIRLIFT_FIREWALL_DATA": list_fire_wall,
            "FIREDOOR_OPENING_FIREWALL_DATA": list_fire_Door,
            "STAIRCASE_IN_PUMP_ROOM": list_st_pump_room,
            "FIRE_DRIVEWAY_RADIUS": list_radius_fdriveway,
            "STAIRCASE_EXCEPTION_DATA": Staircase_exception,
            "LIFT_TOUCHES_TO_LIFT_DOOR": lift_door,
            "FIREWALL_ENCLOSURE_DATA": FireWall_Contain_Data,
            "FIREWALL_HATCH_CHECKS": FireWall_Hatch_Data,
            "FIRE_TOWER_CHECKS": list_firetower_data,
            "GARBAGE_CHUTES_CHECKS": Refuse_chutes_data,
            "PRESSURIZED_STAIRCASE_CHECKS": P_shaft_data,
            "STAIRCASE_LIFT_CHECKS": st_lift,
            "STAIRCASE_BIFURCATED_TOUCHES_FIRE_DOOR": list_stair_bifurcated_fd,
            "FIRE_TOWER_DIRECT_ACCESS_TO_INTERMEDIATE_PUMP": FireTower_touches_inter_Pump,
            "FIRE_DOOR_REQUIRE_FOR_STAIRCASE_AND_LIFT_LOBBY": FD_To_Staircase_and_Lobby,
        })

        returnResponse['code'] = 0

        returnResponse['results'] = returnValueList

        returnResponse["Warnings"] = ErrorMessage

        return returnResponse

class FireBuildings:

    def CheckValidation(self,folder,filename):

        returnResponse = dict()

        ErrorMessage = []

        if (folder is None or filename is None):

            returnResponse['code'] = -1
            msg='Missing Folder Or Filename'
            ErrorMessage.append(msg)
            logging.warning(msg)
            returnResponse['errors'] =ErrorMessage

            return returnResponse

        try:
            logging.info(f"FileName: {filename}")
            logging.info('Loading DXF File ...')
            dxf_path = os.path.join(folder, filename)
            read_dxf = ezdxf.readfile(dxf_path)
            msp = read_dxf.modelspace()

            if msp is None:
                returnResponse['code'] = -1
                returnResponse['errors'] = ErrorMessage.append('ModelSpace is null ')
                return returnResponse
            obj1=AllFireBuildingsData(msp)
            fire_data=obj1.get_fire_buildings_data()

            return fire_data

        except IOError:

            msg = f'Not a DXF file or a generic I/O error.'
            logging.error(msg)
            returnResponse['code'] = -2
            returnResponse['errors'] = ErrorMessage.append(msg)
            return returnResponse

        except ezdxf.DXFStructureError:

            msg = f'Invalid or corrupted DXF file.'
            logging.error(msg)
            returnResponse['code'] = -2

            returnResponse['errors'] = ErrorMessage.append(msg)

            return returnResponse

# --------------------Input Dxf file path------------------------------------------------
from datetime import datetime
import json
# folder =r"C:\Fire_Building_Drawing_Files\Dxf_files"
folder = "D:\A_DWG_DXF_FILE\PUDA_FILES\DXF"
filename = "Prestige191126.dxf"
start_time = datetime.now()
t1 = start_time.strftime("%H:%M:%S")
t1a = datetime.strptime(t1, "%H:%M:%S")
response = FireBuildings()
res = response.CheckValidation(folder, filename)
json_file_path = f"{filename[0:-4]}_version_21.json"
with open(json_file_path, 'w') as json_file:
    json.dump(res, json_file, indent=4)
end_time = datetime.now()
t2 = end_time.strftime("%H:%M:%S")
t2a = datetime.strptime(t2, "%H:%M:%S")
total_time = t2a - t1a
# print(f"{filename}\tTotal Time:{total_time} output file created successfully")
print(f'Fire Buildings Response: {res}\nTotal Time: {total_time}')
