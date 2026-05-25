import live
import json
import os
import pickle
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from skopt import Optimizer
from skopt.space import Real, Integer
import re

"""
TODO:
- (FIXED) Breaks when devices are inserted before the device of interest or new tracks are added
- For stock plugins without a configure button, need a way to filter what parameters are of interest 
- Better parameter range handling (just assuming 0-1 for all third party plugins)
- maybe a small helper that manually tests the min/max values of each param and stores them

"""
class DeviceOptimizer:
    """
    Locate and access parameters of a device in an active Live set.
    All parameters of interest must be configured within Live!
    """

    def __init__(self, device_name: str, track_name: str = None,
                 state_file: str = "saved_state/optimizer_state.pkl",
                 no_restore: bool = False):
        self.name = device_name
        self.track_name = track_name
        self.device = self.locate_device(device_name, track_name=track_name)
        self.raw_params = {param.name: param.value[-1] for param in self.device.parameters}
        self.params = self._clean_params(self.raw_params)

        self.state_file = Path(state_file)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.params_log = self.state_file.parent / "saved_params.json"

        if no_restore:
            self.state_file.unlink(missing_ok=True)
            self.params_log.unlink(missing_ok=True)

        if not self.params_log.exists():
            with open(self.params_log, "w") as f:
                json.dump([], f)  # start with an empty list
            self.round_count = 0
        else:
            with open(self.params_log, "r") as f:
                history = json.load(f)
            self.round_count = len(history)  # resume from last count

        self.opt = self._load_or_create_optimizer()
        self.pending_x = None

    def _optimizer_dimensions(self):
        if self.device.name == "Instrument Rack":
            return [Integer(0, 127) for _ in range(len(self.params))]
        return [Real(0, 1) for _ in range(len(self.params))]

    def _create_optimizer(self):
        return Optimizer(
            dimensions=self._optimizer_dimensions(),
            base_estimator="GP",
            acq_func="EI",
            random_state=42,
        )

    def _load_or_create_optimizer(self):
        if not self.state_file.exists():
            return self._create_optimizer()

        try:
            with open(self.state_file, "rb") as f:
                return pickle.load(f)
        except Exception as exc:
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            invalid_state = self.state_file.with_suffix(f"{self.state_file.suffix}.{timestamp}.invalid")
            self.state_file.rename(invalid_state)
            print(
                f"Could not restore optimizer state from {self.state_file}: {exc}. "
                f"Moved it to {invalid_state} and started a fresh optimizer."
            )
            return self._create_optimizer()

    def locate_device(self, name: str, track_name: str = None):
        live_set = live.Set(scan=False)
        self._scan_live_set(live_set)

        tracks = live_set.tracks if track_name is None else [t for t in live_set.tracks if t.name == track_name]
        devices = [device for t in tracks for device in t.devices]
        for device in devices:
            if name.lower() in device.name.lower():
                return device
        raise Exception(f"No matching device found in Live set for query: {name} on {'any track' if track_name is None else track_name}.")

    def _scan_live_set(self, live_set):
        """Scan AbletonOSC's exported JSON with a fix for pylive group tracks."""
        response = live_set.live.query("/live/song/export/structure")
        if not response or response[0] != 1:
            raise RuntimeError("AbletonOSC did not export the current Live set structure.")

        tempdir = "/tmp" if sys.platform == "darwin" else tempfile.gettempdir()
        json_path = os.path.join(tempdir, "abletonosc-song-structure.json")

        with open(json_path, "r") as fd:
            data = json.load(fd)

        live_set.tracks = []
        live_set.groups = []

        for track_data in data["tracks"]:
            track_group = (
                live_set.tracks[track_data["group_track"]]
                if track_data["group_track"] is not None
                else None
            )

            if track_data["is_foldable"]:
                group_index = len(live_set.groups)
                track = live.Group(live_set, track_data["index"], group_index, track_data["name"], track_group)
                live_set.tracks.append(track)
                live_set.groups.append(track)
            else:
                track = live.Track(live_set, track_data["index"], track_data["name"], track_group)
                live_set.tracks.append(track)
                if track_group:
                    track_group.tracks.append(track)

            for device_index, device_data in enumerate(track_data["devices"]):
                device = live.Device(track, device_index, device_data["name"])
                device.parameters = []
                for parameter_index, parameter_data in enumerate(device_data["parameters"]):
                    parameter = live.Parameter(
                        device,
                        parameter_index,
                        parameter_data["name"],
                        parameter_data["value"],
                    )
                    parameter.min = parameter_data["min"]
                    parameter.max = parameter_data["max"]
                    parameter.is_quantized = parameter_data["is_quantized"]
                    device.parameters.append(parameter)
                track.devices.append(device)

        live_set.scanned = True

    ## update param attributes

    def _clean_params(self,params,pattern:str = r"Macro \d+|Device On"):
        """
        Remove unnecessary parameters relating to default macros and device on/off  
        """
        filtered = {
            name: value
            for name, value in params.items()
            if not re.search(pattern, name)
        }
        return filtered

    def get_params(self):
        return self.params


    def set_params(self, params: dict[str, float]):
        self.params.update(params)

    ## push/pull param attributes from live
    def refresh_params(self):
        self.device = self.locate_device(self.name, track_name=self.track_name)
        params = {param.name: param.value[-1] for param in self.device.parameters}
        return self._clean_params(params)

    def push_params(self):
        self.device = self.locate_device(self.name, track_name=self.track_name)
        for param in self.device.parameters:
            if param.name in self.params:
                param.value = self.params[param.name]

    ## save stuff
    def _log_params(self, score: float | None = None):
        """Append params, round number, and score to a single JSON file."""
        with open(self.params_log, "r") as f:
            history = json.load(f)

        entry = {
            "round": self.round_count,
            "params": self.params,
            "score": score,
        }
        history.append(entry)

        with open(self.params_log, "w") as f:
            json.dump(history, f, indent=2)

    def _save_optimizer(self):
        with open(self.state_file, "wb") as f:
            pickle.dump(self.opt, f)

    ## convert params between optimizer and live formats
    def _vector_to_params(self, x: list[float]) -> dict[str, list]:
        param_ids = [ids[0:3] for ids in self.params.values()]
        updated_params = {}
        for key, param_id, value in zip(self.params.keys(), param_ids, x):
            updated_params[key] = param_id + [value]
        return updated_params

    ## optimizer
    def ask(self) -> dict:
        x = self.opt.ask()
        self.pending_x = x
        return dict(zip(self.params.keys(), (round(v,2) for v in x)))

    def tell(self, score: float, log: bool = True):
        if self.pending_x is None:
            raise RuntimeError("No pending proposal. Call .ask() first.")
        self.opt.tell(self.pending_x, -float(score))
        self.pending_x = None
        if log:
            self._log_params(score=score)
            self.round_count += 1
        self._save_optimizer()
