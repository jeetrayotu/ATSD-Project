import enum
import msgspec
import platform
import re
import rich_click as click
import tempfile

from chevron import render
from collections import defaultdict
from collections import namedtuple
from pathlib import Path
from subprocess import call

AttributeNameDefault = namedtuple("AttributeNameDefaultType", "name,default,type,optional")
InstanceNameID = namedtuple("InstanceNameID", "name,id")
ObjectNameID = namedtuple("ObjectNameID", "name,id")

CAMEL_PATTERN = re.compile(
    r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])"
)

CPP_TYPE_MAP = {
    "INT": "int",
    "DOUBLE": "double",
    "FLOAT": "float",
    "STRING": "const char*",
    "ENUM": "const char*",
    "BOOLEAN": "bool",
}


def to_snake_upper(text: str) -> str:
    return CAMEL_PATTERN.sub("_", text).upper()


def to_snake_lower(text: str) -> str:
    return CAMEL_PATTERN.sub("_", text).lower()


def map_cpp_type(iml_type: str) -> str:
    return CPP_TYPE_MAP.get(iml_type.upper(), iml_type.lower())


def resolve_path(path):
    path = path if isinstance(path, Path) else Path(path)
    return path.expanduser().resolve() if path else path


def Pathback(ctx, param, value):
    if isinstance(value, tuple):
        return [resolve_path(item) for item in value]
    return resolve_path(value)


class MetaModelClassAttribute(msgspec.Struct):
    id: str
    name: str
    type: str
    defaultValue: str = ""
    lowerBound: int = 1
    upperBound: int = 1


class MetaModelClassPort(msgspec.Struct):
    id: str
    name: str
    protocolId: str
    conjugated: bool


class MetaModelClass(msgspec.Struct):
    id: str
    name: str
    attributes: list[MetaModelClassAttribute]
    ports: list[MetaModelClassPort] = []
    isAbstract: bool = False


class MetaModelRelation(msgspec.Struct):
    id: str
    kind: str
    source: str
    target: str
    name: str = ""
    sourceMultiplicity: str = ""
    targetMultiplicity: str = ""


class MetaModelEnumeration(msgspec.Struct):
    name: str
    id: str = ""
    literals: list[str] = []


class MetaModelBehaviourState(msgspec.Struct):
    id: str
    kind: str
    name: str
    entry: str
    exit: str


class MetaModelBehaviourTransition(msgspec.Struct):
    id: str
    source: str
    target: str
    trigger: str
    guard: str
    effect: str


class MetaModelBehaviour(msgspec.Struct):
    states: list[MetaModelBehaviourState]
    transitions: list[MetaModelBehaviourTransition]


class MetaModelProtocolSignalParameter(msgspec.Struct):
    id: str
    name: str
    type: str


class MetaModelProtocolSignal(msgspec.Struct):
    id: str
    name: str
    direction: str
    parameters: list[MetaModelProtocolSignalParameter] = []


class MetaModelProtocol(msgspec.Struct):
    id: str
    name: str
    signals: list[MetaModelProtocolSignal]


class MetaModel(msgspec.Struct):
    classes: list[MetaModelClass]
    relations: list[MetaModelRelation]
    enumerations: list[MetaModelEnumeration]
    behaviours: dict[str, MetaModelBehaviour]
    protocols: list[MetaModelProtocol]


class InstanceModelObject(msgspec.Struct):
    id: str
    classId: str
    name: str
    attributeValues: dict[str, str]


# Item 2: Add InstanceModelConnector and connectors on InstanceModel
class InstanceModelConnector(msgspec.Struct):
    id: str
    sourceObjectId: str
    sourcePortId: str
    targetObjectId: str
    targetPortId: str


class InstanceModel(msgspec.Struct):
    id: str
    name: str
    objects: list[InstanceModelObject]
    connectors: list[InstanceModelConnector] = []


class Model(msgspec.Struct):
    metaModel: MetaModel
    instanceModels: list[InstanceModel]


current_file = Path(__file__)
current_dir = current_file.parent
parent_dir = current_dir.parent
assets_dir = parent_dir / "assets"
vendor_dir = parent_dir / "vendor"
generated_dir = parent_dir / "generated"
generated_dir.mkdir(parents=True, exist_ok=True)

mustache_template = assets_dir / "template.mustache"
model_template = assets_dir / "template.iml.json"


# Item 5: Built-in sys-timing and sys-log protocols
BUILTIN_PROTOCOLS: dict[str, MetaModelProtocol] = {
    "sys-timing": MetaModelProtocol(
        id="sys-timing",
        name="SysTimingProtocol",
        signals=[
            MetaModelProtocolSignal(
                id="sys-timing-informIn",
                name="informIn",
                direction="in",
                parameters=[
                    MetaModelProtocolSignalParameter(
                        id="sys-timing-informIn-ms", name="ms", type="INT"
                    )
                ],
            ),
            MetaModelProtocolSignal(
                id="sys-timing-cancelTimer",
                name="cancelTimer",
                direction="in",
                parameters=[],
            ),
            MetaModelProtocolSignal(
                id="sys-timing-timeout",
                name="timeout",
                direction="out",
                parameters=[],
            ),
        ],
    ),
    "sys-log": MetaModelProtocol(
        id="sys-log",
        name="SysLogProtocol",
        signals=[
            MetaModelProtocolSignal(
                id="sys-log-log",
                name="log",
                direction="in",
                parameters=[
                    MetaModelProtocolSignalParameter(
                        id="sys-log-log-msg", name="message", type="STRING"
                    )
                ],
            ),
        ],
    ),
}


def get_ancestors(class_id: str, parent_map: dict[str, list[str]]) -> set[str]:
    """Return all ancestor class IDs (including class_id itself) via INHERITANCE relations."""
    visited: set[str] = set()
    stack = [class_id]
    while stack:
        curr = stack.pop()
        if curr not in visited:
            visited.add(curr)
            stack.extend(parent_map.get(curr, []))
    return visited


def collect_inherited_attributes(
    class_id: str,
    class_map: dict[str, MetaModelClass],
    parent_map: dict[str, list[str]],
) -> list[MetaModelClassAttribute]:
    """Collect attributes from base classes down to the concrete subclass."""
    ordered_classes: list[str] = []

    def dfs(cid: str):
        for pid in parent_map.get(cid, []):
            if pid not in ordered_classes:
                dfs(pid)
        if cid not in ordered_classes:
            ordered_classes.append(cid)

    dfs(class_id)
    attrs: list[MetaModelClassAttribute] = []
    for cid in ordered_classes:
        attrs.extend(class_map[cid].attributes)
    return attrs


def collect_inherited_ports(
    class_id: str,
    class_map: dict[str, MetaModelClass],
    parent_map: dict[str, list[str]],
) -> list[MetaModelClassPort]:
    """Collect ports from base classes and concrete subclass (subclass overrides same port name)."""
    ordered_classes: list[str] = []

    def dfs(cid: str):
        for pid in parent_map.get(cid, []):
            if pid not in ordered_classes:
                dfs(pid)
        if cid not in ordered_classes:
            ordered_classes.append(cid)

    dfs(class_id)
    ports_by_name: dict[str, MetaModelClassPort] = {}
    for cid in ordered_classes:
        for port in class_map[cid].ports:
            ports_by_name[port.name] = port
    return list(ports_by_name.values())


@click.group()
def main():
    """The entrypoint of the `atsd` application."""


@main.command()
@click.argument("model", default=resolve_path(model_template), callback=Pathback)
def generate(model: Path):  # pyright: ignore [reportRedeclaration]
    model: Model = msgspec.json.decode(model.read_bytes(), type=Model)

    # Index metamodel classes, attributes, protocols, enums, and relations (Items 3, 4, 5, 10)
    class_map: dict[str, MetaModelClass] = {}
    class_id_by_name: dict[str, str] = {}
    all_attribute_defs: dict[str, AttributeNameDefault] = {}

    for cls in model.metaModel.classes:
        assert cls.id not in class_map
        class_map[cls.id] = cls
        class_id_by_name[cls.name] = cls.id

        for attr in cls.attributes:
            assert attr.id not in all_attribute_defs
            default: str = attr.defaultValue
            cpp_type: str = map_cpp_type(attr.type)
            if not default:
                match attr.type.upper():
                    case "INT":
                        default = "0"
                    case "DOUBLE" | "FLOAT":
                        default = "0.0"
                    case "STRING" | "ENUM":
                        default = ""
                    case "BOOLEAN":
                        default = "false"
            # Item 10: lowerBound == 0 marks an optional attribute
            is_optional = attr.lowerBound == 0
            all_attribute_defs[attr.id] = AttributeNameDefault(
                attr.name, default, cpp_type, is_optional
            )

    # Item 4: Parse metamodel relations fully
    parent_map: dict[str, list[str]] = defaultdict(list)
    compositions: list[MetaModelRelation] = []
    references: list[MetaModelRelation] = []
    for rel in model.metaModel.relations:
        match rel.kind.upper():
            case "INHERITANCE":
                # In IML metamodels, source is the subclass and target is the superclass
                parent_map[rel.source].append(rel.target)
            case "COMPOSITION":
                compositions.append(rel)
            case "REFERENCE":
                references.append(rel)

    controller_class_id = class_id_by_name.get("Controller")

    # Item 5: Merge metamodel protocols with built-in system protocols
    protocols_by_id: dict[str, MetaModelProtocol] = dict(BUILTIN_PROTOCOLS)
    for proto in model.metaModel.protocols:
        protocols_by_id[proto.id] = proto

    enums_by_name: dict[str, list[str]] = {
        e.name: e.literals for e in model.metaModel.enumerations
    }

    for instance in model.instanceModels:
        instance_model_name = instance.name
        robot_file = generated_dir / instance_model_name / f"{instance_model_name}.ino"
        robot_file.parent.mkdir(parents=True, exist_ok=True)

        # Group objects by class name in declaration order, tracking both numbered name and raw object
        objects_by_id: dict[str, InstanceModelObject] = {
            obj.id: obj for obj in instance.objects
        }
        class_counts: dict[str, int] = defaultdict(int)
        object_numbered_name: dict[str, str] = {}
        object_index: dict[str, int] = {}

        for obj in instance.objects:
            cls_name = class_map[obj.classId].name
            idx = class_counts[cls_name]
            class_counts[cls_name] += 1
            object_numbered_name[obj.id] = f"{cls_name}{idx}"
            object_index[obj.id] = idx

        # Helper to format attribute values cleanly for C++
        def format_cpp_val(attr_def: AttributeNameDefault, raw_val: str) -> str:
            val = raw_val if raw_val != "" else attr_def.default
            if attr_def.type == "const char*":
                return f'"{val}"'
            return val

        # Build list-based component collections (Items 9, 10, 11, 12, 13, 16)
        robots = []
        controllers = []
        distance_sensors = []
        distance_thresholds = []
        line_trackers = []
        line_channels = []
        buttons = []
        status_leds = []
        motors = []
        motor_drivers = []

        controller_obj: InstanceModelObject | None = None
        controller_var_substitutions: dict[str, str] = {}

        for obj in instance.objects:
            cls_name = class_map[obj.classId].name
            num_name = object_numbered_name[obj.id]
            idx = object_index[obj.id]
            ancestors = get_ancestors(obj.classId, parent_map)
            is_controller = (
                controller_class_id is not None and controller_class_id in ancestors
            )

            # Resolve all inherited + own attributes with defaults (Item 10)
            inherited_attrs = collect_inherited_attributes(
                obj.classId, class_map, parent_map
            )
            attr_entries = []
            attr_dict = {}
            for attr in inherited_attrs:
                attr_def = all_attribute_defs[attr.id]
                has_explicit_val = (
                    attr.id in obj.attributeValues
                    and obj.attributeValues[attr.id] != ""
                )
                # Item 10: Skip optional attributes (lowerBound == 0) if unset and no default
                if attr_def.optional and not has_explicit_val and attr.defaultValue == "":
                    continue

                raw_val = obj.attributeValues.get(attr.id, attr.defaultValue)
                cpp_val = format_cpp_val(attr_def, raw_val)
                const_prefix = (
                    f"CONTROLLER_{idx}" if is_controller else to_snake_upper(num_name)
                )
                const_name = f"{const_prefix}_{to_snake_upper(attr_def.name)}"

                attr_entries.append(
                    {
                        "Name": attr_def.name,
                        "ConstName": const_name,
                        "Type": attr_def.type,
                        "Value": cpp_val,
                        "RawValue": raw_val if raw_val != "" else attr_def.default,
                    }
                )
                attr_dict[attr_def.name] = {
                    "ConstName": const_name,
                    "Type": attr_def.type,
                    "Value": cpp_val,
                    "RawValue": raw_val if raw_val != "" else attr_def.default,
                }

            # Item 3: Identify Controller via metamodel INHERITANCE relations instead of string slicing
            if is_controller:
                controller_obj = obj
                for entry in attr_entries:
                    controller_var_substitutions[entry["Name"]] = entry["ConstName"]
                controllers.append(
                    {
                        "Index": idx,
                        "Name": num_name,
                        "ClassName": cls_name,
                        "Attributes": attr_entries,
                    }
                )
            elif cls_name == "Robot":
                robots.append({"Index": idx, "Name": num_name, **attr_dict})
            elif cls_name == "DistanceSensor":
                distance_sensors.append(
                    {
                        "Index": idx,
                        "Name": num_name,
                        "FuncPrefix": to_snake_lower(num_name),
                        **attr_dict,
                    }
                )
            elif cls_name == "DistanceThreshold":
                distance_thresholds.append({"Index": idx, "Name": num_name, **attr_dict})
            elif cls_name == "LineTracker":
                line_trackers.append(
                    {
                        "Index": idx,
                        "Name": num_name,
                        "FuncPrefix": to_snake_lower(num_name),
                        **attr_dict,
                    }
                )
            elif cls_name == "LineChannel":
                line_channels.append({"Index": idx, "Name": num_name, **attr_dict})
            elif cls_name == "Button":
                buttons.append(
                    {
                        "Index": idx,
                        "Name": num_name,
                        "FuncPrefix": to_snake_lower(num_name),
                        **attr_dict,
                    }
                )
            elif cls_name == "StatusLED":
                # Item 10: Provide explicit HasBlinkInterval flag instead of truthy value check
                has_blink = "blinkIntervalMs" in attr_dict
                status_leds.append(
                    {
                        "Index": idx,
                        "Name": num_name,
                        "FuncPrefix": to_snake_lower(num_name),
                        "HasBlinkInterval": has_blink,
                        **attr_dict,
                    }
                )
            elif cls_name == "Motor":
                # Item 17 resilience: support both pwnPin (current IML) and pwmPin (renamed)
                pwm_attr = attr_dict.get("pwmPin") or attr_dict.get("pwnPin")
                motors.append(
                    {
                        "Index": idx,
                        "Name": num_name,
                        "FuncPrefix": to_snake_lower(num_name),
                        "pwmPin": pwm_attr,
                        **attr_dict,
                    }
                )
            elif cls_name == "MotorDriver":
                motor_drivers.append(
                    {
                        "Index": idx,
                        "Name": num_name,
                        "FuncPrefix": to_snake_lower(num_name),
                        **attr_dict,
                    }
                )

        # Item 6 & 7: Build per-controller port table, Events, and Calls from connectors & protocols
        port_table = []
        events = []
        calls = []
        fire_params_map: dict[str, str] = {}  # param_name -> cpp_type (preserves insertion order)

        # Map each (object_id, port_id) to connected (other_object_id, other_port_id)
        port_connections: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        for conn in instance.connectors:
            port_connections[(conn.sourceObjectId, conn.sourcePortId)].append(
                (conn.targetObjectId, conn.targetPortId)
            )
            port_connections[(conn.targetObjectId, conn.targetPortId)].append(
                (conn.sourceObjectId, conn.sourcePortId)
            )

        if controller_obj is not None:
            ctrl_ports = collect_inherited_ports(
                controller_obj.classId, class_map, parent_map
            )
            for port in ctrl_ports:
                proto = protocols_by_id.get(port.protocolId)
                if proto is None:
                    continue

                connected_endpoints = port_connections.get(
                    (controller_obj.id, port.id), []
                )
                connected_components = [
                    {
                        "ObjectId": target_obj_id,
                        "ObjectName": object_numbered_name[target_obj_id],
                        "ClassName": class_map[objects_by_id[target_obj_id].classId].name,
                        "Index": object_index[target_obj_id],
                        "FuncPrefix": to_snake_lower(object_numbered_name[target_obj_id]),
                    }
                    for target_obj_id, _ in connected_endpoints
                    if target_obj_id in objects_by_id
                ]

                port_signals = []
                for sig in proto.signals:
                    # Conjugation rule:
                    # non-conjugated: in = controller receives, out = controller sends
                    # conjugated: out = controller receives, in = controller sends
                    if port.conjugated:
                        role = "receive" if sig.direction == "out" else "send"
                    else:
                        role = "receive" if sig.direction == "in" else "send"

                    sig_params = [
                        {
                            "Name": p.name,
                            "Type": map_cpp_type(p.type),
                            "ImlType": p.type,
                        }
                        for p in sig.parameters
                    ]
                    param_decl = ", ".join(
                        f"{p['Type']} {p['Name']}" for p in sig_params
                    )
                    param_names = [p["Name"] for p in sig_params]

                    sig_entry = {
                        "PortName": port.name,
                        "SignalName": sig.name,
                        "Trigger": f"{port.name}.{sig.name}",
                        "Role": role,
                        "Parameters": sig_params,
                        "ParamDecl": param_decl,
                        "ParamNames": param_names,
                        "HasParams": len(sig_params) > 0,
                    }
                    port_signals.append(sig_entry)

                    if role == "receive":
                        # Register union of incoming event parameters for fire() signature (Item 14)
                        for p in sig_params:
                            if p["Name"] not in fire_params_map:
                                fire_params_map[p["Name"]] = p["Type"]

                        # Built-in timer timeout is polled unconditionally in loop() (Item 1 / 15)
                        if port.protocolId == "sys-timing":
                            events.append(
                                {
                                    "Trigger": f"{port.name}.{sig.name}",
                                    "PortName": port.name,
                                    "SignalName": sig.name,
                                    "IsTimer": True,
                                    "Parameters": sig_params,
                                }
                            )
                        else:
                            for comp in connected_components:
                                events.append(
                                    {
                                        "Trigger": f"{port.name}.{sig.name}",
                                        "PortName": port.name,
                                        "SignalName": sig.name,
                                        "IsTimer": False,
                                        "Component": comp,
                                        "ComponentClass": comp["ClassName"],
                                        f"Is{comp['ClassName']}": True,
                                        "Parameters": sig_params,
                                    }
                                )
                    else:
                        # Outgoing signal from controller -> method call on Port struct
                        calls.append(
                            {
                                "PortName": port.name,
                                "MethodName": sig.name,
                                "Parameters": sig_params,
                                "ParamDecl": param_decl,
                                "ParamNames": param_names,
                                "ConnectedComponents": connected_components,
                            }
                        )

                port_table.append(
                    {
                        "PortId": port.id,
                        "PortName": port.name,
                        "ProtocolId": port.protocolId,
                        "ProtocolName": proto.name,
                        "Conjugated": port.conjugated,
                        "ConnectedComponents": connected_components,
                        "IsConnected": len(connected_components) > 0,
                        "Signals": port_signals,
                    }
                )

        # Build fire() parameter list and argument mappings for each event (Item 14)
        fire_params = [
            {"Name": pname, "Type": ptype}
            for pname, ptype in fire_params_map.items()
        ]
        fire_param_decl = "".join(
            f", {p['Type']} {p['Name']}" for p in fire_params
        )
        fire_zero_args = "".join(", 0" for _ in fire_params)

        for ev in events:
            ev_param_names = {p["Name"] for p in ev["Parameters"]}
            comp_prefix = ev["Component"]["FuncPrefix"] if not ev["IsTimer"] else ""
            call_args = []
            for fp in fire_params:
                if fp["Name"] in ev_param_names:
                    # e.g., cm -> cm, line_left / line_center / line_right for LineTracker
                    if ev.get("ComponentClass") == "LineTracker":
                        call_args.append(f"{comp_prefix}_{fp['Name']}")
                    else:
                        call_args.append(fp["Name"])
                else:
                    call_args.append("0")
            ev["FireArgs"] = "".join(f", {arg}" for arg in call_args)

        # Item 13: Port method metadata from protocol signals (LedProtocol & MotorProtocol)
        led_signals = []
        motor_signals = []
        for p_entry in port_table:
            if p_entry["ProtocolName"] == "LedProtocol":
                led_signals = [
                    s for s in p_entry["Signals"] if s["Role"] == "send"
                ]
            elif p_entry["ProtocolName"] == "MotorProtocol":
                motor_signals = [
                    s for s in p_entry["Signals"] if s["Role"] == "send"
                ]

        # Item 13: Derive motor sides from Side enum or configured motor instances
        motor_sides = list(enums_by_name.get("Side", []))
        if not motor_sides:
            motor_sides = [m["side"]["RawValue"] for m in motors if "side" in m]

        # Item 8: Word-boundary regex substitution for state machine actions/guards
        sorted_subs = sorted(
            controller_var_substitutions.items(),
            key=lambda item: len(item[0]),
            reverse=True,
        )
        compiled_subs = [
            (re.compile(rf"\b{re.escape(k)}\b"), v) for k, v in sorted_subs
        ]

        def substitute_vars(expr: str) -> str:
            result = expr
            for rx, replacement in compiled_subs:
                result = rx.sub(replacement, result)
            return result

        states_render = []
        initial_state_data = {}

        if controller_obj is not None:
            # Find behaviour attached to the controller class (or ancestor)
            behaviour = None
            for cid in [controller_obj.classId] + parent_map.get(
                controller_obj.classId, []
            ):
                if cid in model.metaModel.behaviours:
                    behaviour = model.metaModel.behaviours[cid]
                    break

            if behaviour is not None:
                states_by_id = {st.id: st for st in behaviour.states}
                transitions_by_source = defaultdict(list)

                for tr in behaviour.transitions:
                    tr_data = {}
                    for k3, v3 in msgspec.structs.asdict(tr).items():
                        d = states_by_id[v3].name if k3 == "target" else v3
                        if k3 in ("trigger", "guard", "effect"):
                            d = substitute_vars(d)
                        tr_data["Transition" + k3[0].upper() + k3[1:]] = d
                    transitions_by_source[tr.source].append(tr_data)

                for st in behaviour.states:
                    st_data = {"Transitions": transitions_by_source[st.id]}
                    for k3, v3 in msgspec.structs.asdict(st).items():
                        d = substitute_vars(v3) if k3 in ("entry", "exit") else v3
                        st_data["State" + k3[0].upper() + k3[1:]] = d
                    states_render.append(st_data)

                    if st.kind == "initial":
                        initial_state_data = {
                            f"Initial{k}": v for k, v in st_data.items()
                        }

        render_data = {
            "InstanceModelName": instance_model_name,
            # Component lists (Items 9, 11, 12, 16)
            "Robots": robots,
            "HasRobots": len(robots) > 0,
            "Controllers": controllers,
            "HasControllers": len(controllers) > 0,
            "DistanceSensors": distance_sensors,
            "HasDistanceSensors": len(distance_sensors) > 0,
            "DistanceThresholds": distance_thresholds,
            "HasDistanceThresholds": len(distance_thresholds) > 0,
            "LineTrackers": line_trackers,
            "HasLineTrackers": len(line_trackers) > 0,
            "LineChannels": line_channels,
            "HasLineChannels": len(line_channels) > 0,
            "Buttons": buttons,
            "HasButtons": len(buttons) > 0,
            "StatusLEDs": status_leds,
            "HasStatusLEDs": len(status_leds) > 0,
            "Motors": motors,
            "HasMotors": len(motors) > 0,
            "MotorDrivers": motor_drivers,
            "HasMotorDrivers": len(motor_drivers) > 0,
            # Port, Event, Call & Behaviour metadata (Items 6, 7, 13, 14, 15)
            "Ports": port_table,
            "Events": events,
            "Calls": calls,
            "LedSignals": led_signals,
            "MotorSignals": motor_signals,
            "MotorSides": motor_sides,
            "FireParams": fire_params,
            "FireParamDecl": fire_param_decl,
            "FireZeroArgs": fire_zero_args,
            "States": states_render,
            **initial_state_data,
        }

        with (
            tempfile.NamedTemporaryFile("w+") as tf,
            robot_file.open("w+") as rf,
            mustache_template.open() as f,
        ):
            render_text = render(f, render_data)

            system = platform.system()
            if system in ("Windows", "Linux"):
                tf.write(render_text)
                tf.flush()

                if system == "Windows":
                    call(
                        [vendor_dir / "clang-format-windows-x64.exe", tf.name],
                        stdout=rf,
                    )
                else:
                    call(["chmod", "+x", vendor_dir / "clang-format-linux-x64"])
                    call([vendor_dir / "clang-format-linux-x64", tf.name], stdout=rf)
            else:
                rf.write(render_text)


if __name__ == "__main__":
    main()