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
from rich import print
from rich.pretty import pprint
from subprocess import call

# A named tuple of an attribute name and default value.
# The `name` and `default` values for instances of this tuple
# can be accessed using indices or attribute names.
AttributeNameDefault = namedtuple("AttributeNameDefaultType", "name,default,type")

# A named tuple of a model instance name and id.
# The `name` and `id` values for the instances of this tuple
# can be accessed using indices or attribute names.
InstanceNameID = namedtuple("InstanceNameID", "name,id")

# A named tuple of a object name and id.
# The `name` and `id` values for the instances of this tuple
# can be accessed using indices or attribute names.
ObjectNameID = namedtuple("ObjectNameID", "name,id")


def resolve_path(path):
    """
    Expands user directories in Pathlib Path objects and resolves them
    to their absolute path.
    """

    # Convert `path` into a Pathlib Path object if
    # it isn't one already.
    path = path if isinstance(path, Path) else Path(path)

    # Expand user directories and resolve to absolute path.
    return path.expanduser().resolve() if path else path


def Pathback(ctx, param, value):
    """
    Takes a context object, a parameter name, and a parameter value
    and returns a fully-resolved filesystem path. Loops over tuples
    and converts its items as well.
    """

    # If the parameter value is a tuple, resolve its items.
    if isinstance(value, tuple):
        return [resolve_path(item) for item in value]

    # Return a resolved filesystem path.
    return resolve_path(value)


# A `msgspec` structure for a metamodel class attribute,
# storing an id, a name, a type, and a default value.
class MetaModelClassAttribute(msgspec.Struct):
    id: str
    name: str
    type: str
    defaultValue: str


# A `msgspec` structure for a metamodel class port,
# storing an id, a name, a protocol id, and a conjugation status.
class MetaModelClassPort(msgspec.Struct):
    id: str
    name: str
    protocolId: str
    conjugated: bool


# A `msgspec` structure for a metamodel class,
# storing an id, a name, a list of metamodel class attributes,
# and a list of metamodel class ports.
class MetaModelClass(msgspec.Struct):
    id: str
    name: str
    attributes: list[MetaModelClassAttribute]
    ports: list[MetaModelClassPort] = []


# A `msgspec` structure for a metamodel relation,
# storing a name and the kind of relationship.
class MetaModelRelation(msgspec.Struct):
    id: str
    kind: str
    source: str
    target: str
    name: str
    sourceMultiplicity: str
    targetMultiplicity: str


# An enumeration for the mounting position of
# the distance sensor.
class MountPosition(enum.Enum):
    front = "front"
    rear = "rear"
    left = "left"
    right = "right"


# An enumeration for the LED color.
class Colour(enum.Enum):
    red = "red"
    green = "green"
    blue = "blue"
    white = "white"
    off = "off"
    yellow = "yellow"


# An enumeration for the line channel position.
class ChannelPosition(enum.Enum):
    left = "left"
    center = "center"
    right = "right"


# An enumeration for which side the motor is on.
class Side(enum.Enum):
    left = "left"
    right = "right"


# A `msgspec` structure for a metamodel enumeration,
# storing a name.
class MetaModelEnumeration(msgspec.Struct):
    name: str


# A `msgspec` structure for a metamodel behaviour state,
# storing an id, the kind of behaviour, a name,
# an entry command, and an exit command.
class MetaModelBehaviourState(msgspec.Struct):
    id: str
    kind: str
    name: str
    entry: str
    exit: str


# A `msgspec` structure for a metamodel behaviour transition,
# storing an id, a source, a target, a trigger, a guard, and an effect.
class MetaModelBehaviourTransition(msgspec.Struct):
    id: str
    source: str
    target: str
    trigger: str
    guard: str
    effect: str


# A `msgspec` structure for a metamodel behaviour,
# storing a list of metamodel behaviour states and
# a list of metamodel behaviour transitions.
class MetaModelBehaviour(msgspec.Struct):
    states: list[MetaModelBehaviourState]
    transitions: list[MetaModelBehaviourTransition]


# A `msgspec` structure for a metamodel protocol signal parameter,
# storing an id, a name, and a type.
class MetaModelProtocolSignalParameter(msgspec.Struct):
    id: str
    name: str
    type: str


# A `msgspec` structure for a metamodel protocol signal,
# storing an id, a name, a direction, and a list of metamodel protocol signal parameters.
class MetaModelProtocolSignal(msgspec.Struct):
    id: str
    name: str
    direction: str
    parameters: list[MetaModelProtocolSignalParameter] = []


# A `msgspec` structure for a metamodel protocol,
# storing an id, a name, and a list of metamodel protocol signals.
class MetaModelProtocol(msgspec.Struct):
    id: str
    name: str
    signals: list[MetaModelProtocolSignal]


# A `msgspec` structure for a metamodel,
# storing a list of metamodel classes,
# a list of metamodel relations,
# a list of metamodel enumerations,
# a list of dictionaries of strings and metamodel behaviours,
# and a list of metamodel protocols.
class MetaModel(msgspec.Struct):
    classes: list[MetaModelClass]
    relations: list[MetaModelRelation]
    enumerations: list[MetaModelEnumeration]
    behaviours: dict[str, MetaModelBehaviour]
    protocols: list[MetaModelProtocol]


# A `msgspec` structure for an instance model object,
# storing a class ID, a name, and a dictionary
# of string attribute values.
class InstanceModelObject(msgspec.Struct):
    id: str
    classId: str
    name: str
    attributeValues: dict[str, str]


# A `msgspec` structure for an instance model,
# storing a name and a list of instance model objects.
class InstanceModel(msgspec.Struct):
    id: str
    name: str
    objects: list[InstanceModelObject]


# A `msgspec` structure for a model, storing a metamodel
# and a list of instance models.
class Model(msgspec.Struct):
    metaModel: MetaModel
    instanceModels: list[InstanceModel]


# The python file currently running as a Pathlib Path object.
current_file = Path(__file__)

# The directory of the python file currently running
# as a Pathlib Path object.
current_dir = current_file.parent

# The immediate parent directory of the directory
# of the python file currently running
# as a Pathlib Path object.
parent_dir = current_dir.parent

# The assets directory as a Pathlib Path object.
assets_dir = parent_dir / "assets"

# The vendor directory as a Pathlib Path object.
vendor_dir = parent_dir / "vendor"

# The directory to store generated Arduino C++ files
# as a Pathlib Path object.
# This directory is made if it doesn't exist yet.
generated_dir = parent_dir / "generated"
generated_dir.mkdir(parents=True, exist_ok=True)

# The directory of the mustache and IML model templates
# as a Pathlib Path object.
mustache_template = assets_dir / "template.mustache"
model_template = assets_dir / "template.iml.json"

# The list of classes with subclasses
classes_with_subclasses = ("Controller",)


def incrementObjectName(originalObjectName, objectClassID, instances, instance_name_id):
    """
    If more than one instance of a component exists,
    add the current instance number to the component name.
    """
    count = 0
    objectName = f"{originalObjectName}{count}"
    while (objectName, objectClassID) in instances[instance_name_id]:
        count += 1
        objectName = f"{originalObjectName}{count}"
    return objectName


def removeSubclassName(name):
    """
    Replace subclass names with the parent class.
    """
    for cls in classes_with_subclasses:

        # If the subclass contains the parent class
        # and does not start with it, find the first
        # instance of the parent class name and remove
        # everything before it.
        if cls in name and not name.startswith(cls):
            cls_index = name.find(cls)
            name = name[cls_index:]

    return name


@click.group()
def main():
    """
    The entrypoint of the `atsd` application.
    """


@main.command()
@click.argument("model", default=resolve_path(model_template), callback=Pathback)
def generate(model: Path):  # pyright: ignore [reportRedeclaration]
    """
    The subcommand to generate the Arduino C++ files.
    Takes an optional path to a IML model file and resolves it into a Pathlib Path.
    """

    # Reads the IML model file into a `msgspec` Model structure.
    model: Model = msgspec.json.decode(model.read_bytes(), type=Model)

    allAttributeValues = {}
    allClassIDs = {}
    for cls in model.metaModel.classes:
        # Ensure that the class ID doesn't already exist
        # in the dictionary of class IDs. If not,
        # add its name and ID.
        assert cls.id not in allClassIDs
        allClassIDs[cls.id] = cls.name

        for attr in cls.attributes:
            # Ensure that the attribute ID doesn't already exist
            # in the dictionary of attribute IDs. If not, get or
            # set its default values, set its types, then add it
            # using its name, ID, type, and default.
            assert attr.id not in allAttributeValues
            default: str = attr.defaultValue
            t: str = attr.type.lower()
            match attr.type:
                case "STRING" | "ENUM":
                    t = "char*"
                case "BOOLEAN":
                    t = "bool"
            if not default:
                match attr.type:
                    case "INT":
                        default = "0"
                    case "DOUBLE":
                        default = "0.0"
                    case "STRING":
                        default = ""
                    case "BOOLEAN":
                        default = "false"
            allAttributeValues[attr.id] = AttributeNameDefault(attr.name, default, t)

    instances = defaultdict(dict)
    for instance in model.instanceModels:
        instance_name_id = InstanceNameID(instance.name, instance.id)

        for obj in instance.objects:
            # Get the numbered object name.
            objectName = incrementObjectName(
                allClassIDs[obj.classId], obj.classId, instances, instance_name_id
            )

            # For every attribute of every component in an instance model object,
            # replace the attribute ID with the attribute name, and keep the value.
            instances[instance_name_id][ObjectNameID(objectName, obj.classId)] = {
                allAttributeValues[k]: v for k, v in obj.attributeValues.items()
            }

    for (
        instance_model_name,
        instance_model_id,
    ), instance_model_info in instances.items():
        # Set the path of the Arduino C++ file and create its parent diretory.
        robot_file = generated_dir / instance_model_name / f"{instance_model_name}.ino"
        robot_file.parent.mkdir(parents=True, exist_ok=True)

        render_data = {"InstanceModelName": instance_model_name, "States": []}
        for (object_name, object_id), v1 in instance_model_info.items():
            # This enables or disables sections of the code related to
            # present or missing components.
            render_data[object_name] = True
            for cls in classes_with_subclasses:
                if cls in object_name and not object_name.startswith(cls):
                    render_data[
                        incrementObjectName(
                            cls,
                            object_id,
                            instances,
                            (instance_model_name, instance_model_id),
                        )
                    ] = True

            # Compile the regex pattern in advance.
            # Adapted From:
            # Answer: https://stackoverflow.com/a/1176023
            pattern = re.compile(
                r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])"
            )

            # Create a dictionary of component names and their variable counterparts in the Arduino C++ code.
            componentTemplateName = {}
            for k2, v2 in v1.items():
                componentTemplateName[k2.name] = removeSubclassName(
                    f"{pattern.sub('_', object_name)}_{pattern.sub('_', k2.name)}"
                ).upper()

                # Combine the name of the component with a capitalized
                # version of the attribute name, and set its value
                # to the attribute value.
                name = removeSubclassName(
                    object_name + k2.name[0].upper() + k2.name[1:]
                )

                # Wrap strings / character arrays in quotes.
                render_data[name] = f'"{v2}"' if k2.type == "char*" else v2

                # Add the component type as well.
                render_data[f"{name}_type"] = k2.type

            # Sort the component template names so that components
            # with other component names aren't mangled, such as `pin`
            # and `pinMode`.
            componentTemplateName = dict(
                sorted(
                    componentTemplateName.items(),
                    key=lambda item: len(item[0]),
                    reverse=True,
                )
            )

            # If the object is in the list of metamodel behaviours,
            # add its states and transitions to the data to be written
            # to the mustache template.
            if object_id in model.metaModel.behaviours:
                behaviours = model.metaModel.behaviours[object_id]

                # TODO: Switch all the mustache checks to this format.
                states = {state.id: state for state in behaviours.states}
                transitions = defaultdict(list)
                for transition in behaviours.transitions:
                    transition_data = {}
                    for k3, v3 in msgspec.structs.asdict(transition).items():

                        # If the transition item is a target, replace the target
                        # id with the state being transitioned to.
                        d = states[v3].name if k3 == "target" else v3

                        # Replace model variable names with template variable names
                        # in triggers, guards, and effects.
                        if k3 in ("trigger", "guard", "effect"):
                            for k4, v4 in componentTemplateName.items():
                                d = d.replace(k4, v4)

                        # Capitalize the transition name and prefix with "Transition".
                        transition_data["Transition" + k3[0].upper() + k3[1:]] = d

                    transitions[transition.source].append(transition_data)

                for state in behaviours.states:

                    # Add the transitions associated with the current state to the list of state transitions
                    # in the template data.
                    state_data = {"Transitions": transitions[state.id]}

                    for k3, v3 in msgspec.structs.asdict(state).items():
                        d = v3

                        # Replace model variable names with template variable names
                        # in entry and exit actions.
                        if k3 in ("entry", "exit"):
                            for k4, v4 in componentTemplateName.items():
                                d = d.replace(k4, v4)

                        # Capitalize the state name and prefix with "State".
                        state_data["State" + k3[0].upper() + k3[1:]] = d

                    render_data["States"].append(state_data)

                    # If the initial state, prefix with "Initial" and add as-is to the template data.
                    if state.kind == "initial":
                        render_data |= {f"Initial{k}": v for k, v in state_data.items()}

        # Open a temporary file and the Arduino C++ in write mode
        # and the mustache template in read mode,
        with (
            tempfile.NamedTemporaryFile("w+") as tf,
            robot_file.open("w+") as rf,
            mustache_template.open() as f,
        ):
            # Write the template data to the template.
            render_text = render(f, render_data)

            system = platform.system()
            if system in ("Windows", "Linux"):
                # Write the rendered template file to the temporary file.
                tf.write(render_text)
                tf.flush()

                # Format the temporary file and write it to the Arduino C++ file.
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


# If running as a script, use the entrypoint.
if __name__ == "__main__":
    main()
