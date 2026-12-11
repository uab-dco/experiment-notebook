#!/usr/bin/env python3
"""Module to define global option classes that can be instantiated only once,
and that can semi-automatically create command-line interfaces based on the
user's definition of configurable variables.

Basic usage:

    ```options = GlobalOptions()```

Properties are added by decorating functions. Multiple inheritance is possible with classes that decorate
CLI properties, just make sure to subclass from GlobalOptions.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2021/02/06"

from typing import TYPE_CHECKING
import os
import sys
import argparse
import itertools
import inspect
import difflib

import enb
from .._misc import split_camel_case, Singleton, get_defining_class_name, remove_argparse_action
from .aini import ini

if TYPE_CHECKING:
    from collections.abc import Callable, ItemsView, Iterator, Mapping
    from typing import Any, NoReturn, TypeVar
    F = TypeVar("F", bound=Callable)
    C = TypeVar("C", bound=type)


def _write_stderr(message: str) -> None:
    """Write a line to the standard error as it is (enb's print would wrap it, and it may not exist yet)."""
    sys.stderr.write(message + "\n")
    sys.stderr.flush()


class ValidationAction(argparse.Action):
    """Base class for defining custom parser validation actions.
    """

    @classmethod
    def assert_valid_value(cls, value) -> None:
        raise NotImplementedError()

    @classmethod
    def check_valid_value(cls, value) -> bool:
        try:
            cls.assert_valid_value(value)
            return True
        except AssertionError:
            return False

    @classmethod
    def modify_value(cls, value):
        return value

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace, value,
                 option_string: str | None = None) -> None:
        try:
            value = self.modify_value(value=value)
            self.assert_valid_value(value)
        except Exception as ex:
            parser.print_help()
            print()
            print(f"PARAMETER ERROR [{option_string}]: {repr(ex)} WITH VALUE [{value}]")
            raise ex
        setattr(namespace, self.dest, value)


class PathAction(ValidationAction):
    @classmethod
    def modify_value(cls, value: str) -> str:
        return os.path.abspath(os.path.realpath(os.path.expanduser(value)))


class ExistingDirAction(PathAction):
    """ArgumentParser action that verifies that argument is an existing dir
    """

    @classmethod
    def assert_valid_value(cls, target_dir: str) -> None:
        """Assert that target_dir is a readable dir
        """
        assert os.path.isdir(target_dir), f"{target_dir} should be an existing directory"


class ReadableDirAction(ExistingDirAction):
    """ArgumentParser action that verifies that argument is an existing,
    readable dir
    """

    @classmethod
    def assert_valid_value(cls, target_dir: str) -> None:
        """Assert that target_dir is a readable dir
        """
        super().assert_valid_value(target_dir)
        assert os.access(target_dir, os.R_OK), f"Cannot read from directory {target_dir}"


class WritableDirAction(ExistingDirAction):
    """ArgumentParser action that verifies that argument is an existing,
    writable dir
    """

    @classmethod
    def assert_valid_value(cls, target_dir: str) -> None:
        """Assert that target_dir is a readable dir
        """
        super().assert_valid_value(target_dir)
        assert os.access(target_dir, os.W_OK), f"Cannot write into directory {target_dir}"


def _assert_creable_dir(target_dir: str) -> None:
    """Raise ValueError if the missing directory target_dir cannot be created, without creating anything:
    the closest of its parents that exists must be a directory where new entries can be made.
    """
    path = os.path.join(os.getcwd(), target_dir)
    while not os.path.exists(path) and path != os.path.dirname(path):
        path = os.path.dirname(path)
    if not (os.path.isdir(path) and os.access(path, os.W_OK | os.X_OK)):
        raise ValueError(f"{target_dir} is not a directory and cannot be created")


class WritableOrCreableDirAction(ExistingDirAction):
    """ArgumentParser action that verifies that argument is either an existing writable dir
    or a writable parent exists.
    """

    @classmethod
    def assert_valid_value(cls, target_dir: str) -> None:
        """Assert that target_dir is a writable dir, or its parent exists
        and is writable.
        """
        try:
            WritableDirAction.assert_valid_value(target_dir)
        except AssertionError:
            if os.path.exists(target_dir):
                if not os.path.isdir(target_dir):
                    raise ValueError(f"{target_dir} exists but is not a directory")
            else:
                _assert_creable_dir(target_dir)


class ReadableOrCreableDirAction(ExistingDirAction):
    @classmethod
    def assert_valid_value(cls, target_dir: str) -> None:
        """Assert that target_dir is a readable dir, or its parent exists
        and is writable.
        """
        try:
            ReadableDirAction.assert_valid_value(target_dir)
        except AssertionError:
            if os.path.exists(target_dir):
                if not os.path.isdir(target_dir):
                    raise ValueError(f"{target_dir} exists but is not a directory")
            else:
                _assert_creable_dir(target_dir)


class PositiveFloatAction(ValidationAction):
    """Check that a numerical value is greater than zero.
    """

    @classmethod
    def assert_valid_value(cls, value: float | str) -> None:
        assert float(value) > 0


class PositiveIntegerAction(PositiveFloatAction):
    """Check that value is an integer and greater than zero.
    """

    @classmethod
    def assert_valid_value(cls, value: float | str) -> None:
        assert float(value) == int(value)
        super().assert_valid_value(value)


class SingletonCLI(metaclass=Singleton):
    """Singleton class that holds a set of CLI options.

    When instantiated first, it reads CLI options, retaining class defaults when not specified.
    When instantiated next, a reference to the instance created first is returned.
    Therefore, every module share the same options instance (beware of this when modifying values).

    New CLI properties can be defined using the :meth:`enb.singleton_cli.SingletonCLI.property` decorator.
    Properties are defined using the decorated function's name.

    The following internal attributes control the class' behavior:

        - `_parsed_properties`: a live dictionary of stored properties
        - `_setter_functions`: a dictionary storing the decorated functions that server
          play a role as setters of new variable values.
    """
    # Stored property values
    _name_to_property = {}
    # All property aliases, also to avoid redefinition
    _alias_to_name = {}
    # Setter functions for the properties
    _name_to_setter = {}
    # Default name for the first group if none is provided
    _general_options_name = "General Options"
    _general_options_description = "Uncategorized options"
    _current_group_name = _general_options_name
    _current_group_description = _general_options_description
    # Store group of parameters indexed by property name
    _name_to_group = {}
    # Argument parser built dynamically as properties are defined
    _argparser = argparse.ArgumentParser(
        # formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        argument_default=None,
        description="A number of options can be set via the command line interface, then "
                    "accessed via enb.config.options.property_name. All of them are optional, "
                    "and may be interpreted differently by enb core modules and client code.",
        add_help=not enb.is_enb_cli,
        # No abbreviations: scripts using enb have their own arguments, and `--plot` of a script must not be
        # taken as an abbreviation of enb's `--plot_dir`
        allow_abbrev=False)
    # Set to True after initialization
    _custom_attribute_handler_active = False

    def __init__(self) -> None:
        """Initializer guaranteed to be called once thanks to the Singleton metaclass.
        """
        # The _parsed_properties is the live dictionary of stored properties
        # Parse CLI options once, the first time the singleton instance is created.
        # The -h option is removed if called from the main command line, which
        # has a different argparsing system and -h should not be "kidnapped" by
        # config.options.
        try:
            original_option_string_actions = list(self._argparser._option_string_actions)

            # Precedence: command line > ini files > default in the code. To tell what has been given in the command
            # line, every option starts as None in the namespace: argparse then does not apply the defaults, and
            # (e.g., for the count options) the ini value is replaced instead of added to.
            actions = [action for action in self._argparser._actions if action.dest in self._alias_to_name]
            namespace = argparse.Namespace(**{action.dest: None for action in actions})
            known_args, unknown_args = self._argparser.parse_known_args(namespace=namespace)

            self._cli_given = set()
            for action in actions:
                name = self._alias_to_name[action.dest]
                value = getattr(known_args, action.dest)
                if value is None:
                    value = self._default_value(action, name)
                else:
                    self._cli_given.add(name)
                self._name_to_property[name] = value

            # The setter values are activated only for python-source modifications
            self._custom_attribute_handler_active = True

            # Report unrecognized arguments only for the main process
            if os.path.basename(sys.argv[0]) != self.worker_script_name:
                self._report_unrecognized(unknown_args)
        finally:
            self._argparser._option_string_actions = original_option_string_actions

    def _default_value(self, action: argparse.Action, name: str):
        """The default value of an option, as the command line parser would have obtained it: the strings of the
        .ini files go through the type of the argument. Errors are reported naming the .ini file and the key.
        """
        value = action.default
        if isinstance(value, str) and action.type is not None:
            try:
                value = action.type(value)
            except (argparse.ArgumentTypeError, TypeError, ValueError) as ex:
                self._exit_with_invalid_value(name, action.default, ex)
        if value is not None and action.choices is not None and value not in action.choices:
            self._exit_with_invalid_value(
                name, value, f"it must be one of {', '.join(str(c) for c in action.choices)}")
        return value

    def _exit_with_invalid_value(self, name: str, value: object, ex: Exception | str) -> NoReturn:
        """Exit with a one-line message (no usage and no traceback) that names the option, its value and where
        the value comes from (the command line or an .ini file).
        """
        if name in getattr(self, "_cli_given", ()):
            origin = "the command line"
        else:
            path = ini.source_of(name)
            origin = f"the .ini file {path}" if path else "the default value defined in the code"
        message = str(ex) or type(ex).__name__
        _write_stderr(f"enb: invalid value {value!r} for option {name!r} in {origin}: {message}")
        sys.exit(2)

    def _report_unrecognized(self, unknown_args: list[str]) -> None:
        """Warn about the arguments that enb did not recognize: always if they look like a typo of an enb option
        (the script may also have its own arguments, which are left alone), and with -v for the rest.
        """
        if enb.is_enb_cli:
            # The arguments of the `enb` command are those of its subcommands
            return
        long_names = sorted(string.lstrip("-") for string in self._argparser._option_string_actions
                            if string.startswith("--"))
        for arg in unknown_args:
            if not arg.startswith("-"):
                continue
            name = arg.lstrip("-").split("=")[0]
            suggestion = difflib.get_close_matches(name, long_names, n=1, cutoff=0.8) if len(name) >= 4 else []
            if suggestion:
                _write_stderr(f"Warning: unrecognized parameter {arg!r}. Did you mean '--{suggestion[0]}'? "
                              f"(If it is an argument of your own script, ignore this message.)")
            elif self._name_to_property.get("verbose"):
                print(f"Warning: unrecognized parameter {repr(arg)}")

    def run_setters(self) -> None:
        """Run the setter function of every option that is not None, which validates and normalizes its value.
        This is done once, at the end of the import of enb. An invalid value stops the execution with a short message
        that names the option, its value and where it comes from (the command line or an .ini file).
        """
        for name, value in list(self._name_to_property.items()):
            if value is None:
                continue
            try:
                self.__setattr__(name, value)
            except Exception as ex:  # pylint: disable=broad-except
                self._exit_with_invalid_value(name, value, ex)

    @classmethod
    def assert_setter_signature(cls, f: Callable) -> None:
        """Assert that f has a valid setter signature, or raise a SyntaxError.
        """
        if not callable(f):
            raise SyntaxError(f"{f} is not callable. Please see the {cls.property} decorator "
                              f"for more information.")

        if len(inspect.signature(f).parameters) != 2:
            raise SyntaxError(f"{f} must have exactly two arguments, "
                              f"but {repr(tuple(inspect.signature(f).parameters.keys()))} was found instead. "
                              f"Please see the {cls.property} decorator for more information.")

    @classmethod
    def property(cls, *aliases: str, group_name: str | None = None, group_description: str | None = None,
                 **kwargs) -> Callable[[F], F]:
        """Decorator for (optional) properties that can be automatically parsed
        using argparse, and also programmatically (the setter is
        created by default when the getter is defined).

        Automatic CLI interface help is produced based on the docstring (sets the help= argument)
        and `kargs` (these may overwrite the help string).

        Functions being decorated play a role similar to
        the `@x.setter`-decorated function in the regular @property protocol, with the following important
        observations:

        - Decorated functions are called whenever
          `options.property_name = value` is used, where `options` is a SingletonCLI instance and `property_name` is one
          of its defined properties.

        - The decorated functions' docstrings are used as help for those arguments.

        - If a None value is returned, the property is updated (e.g., defining a function
          with a single `pass` line) with the original value without any transformation.
          No need to update the enb.config.options instance directly.

        - If a non-None value is returned, that value is used instead.
          To set a property value to `None`, `self._parsed_properties` dict must be updated manually by
          the decorated function.

        - Subclasses may choose to raise an exception if a read-only property is trying to be set.

        - CLI validation capabilities are provided by the argparse.Action subclasses defined above.

        Note that modules and client code may choose to act differently than these options are intended.

        Default values are taken from the file-based configuration proxy in ainit

        :param aliases: a list of aliases that can be used for the property in the command line.

        :param group_name: the name of the group of parameters to be used. If None, the defining classe's name
          is adapted. If unavailable, the last employed group is assumed.

        :param group_name: the description of the group of parameters to be used. If None, the defining classe's
          docstring is used. If unavailable, the last employed group is assumed.

        :param group_description: description of the current group of parameters. If none, it is taken from
          the calling class' docstring.

        :param kwargs: remaining arguments to be passed when initializing
          :class:`argparse.ArgumentParser` instances. See that class
          for detailed help on available parameters and usage.
        """
        # Make sure that the right reference is stored in the closure of property_setter_wrapper
        kwargs = dict(kwargs)
        try:
            default = kwargs["default"]
        except KeyError:
            default = None

        class PropertySetterWrapper:
            """Wrapper that is executed when defining a new property.
            It performs the argparse and internal updates to actually keep track
            of definitions.
            """
            closure_group_name = group_name
            closure_group_description = group_description
            closure_cls = cls

            def __call__(self, decorated_method: F) -> F:
                try:
                    kwargs["default"] = ini.get_key("enb.config.options", decorated_method.__name__) \
                        if default is None else default
                except KeyError as ex:
                    if default is not None:
                        kwargs["default"] = default
                    else:
                        raise SyntaxError(f"Could not find default value for option {repr(decorated_method.__name__)} "
                                          f"in the call nor in any of the known .ini files.") from ex

                cls.assert_setter_signature(decorated_method)

                # Update argument group name and description
                defining_class_name = get_defining_class_name(decorated_method)

                if self.closure_group_name is None:
                    if defining_class_name is not None:
                        # From https://www.geeksforgeeks.org/python-split-camelcase-string-to-individual-strings/
                        self.closure_group_name = split_camel_case(defining_class_name)
                    else:
                        self.closure_group_name = self.closure_cls._current_group_name
                self.closure_cls._current_group_name = self.closure_group_name

                # Automatically define new groups when needed
                try:
                    # Existing group case
                    arg_group = self.closure_cls._name_to_group[self.closure_cls._current_group_name]
                    if self.closure_group_description is not None:
                        if self.closure_cls._current_group_name is None:
                            self.closure_cls._current_group_name = self.closure_group_description
                        elif arg_group.description is None:
                            arg_group.description = self.closure_group_description
                        else:
                            assert arg_group.description == self.closure_group_description, \
                                (arg_group.description, self.closure_group_description)

                except KeyError:
                    # New group case, set empty name for now
                    self.closure_cls._name_to_group[self.closure_cls._current_group_name] = \
                        self.closure_cls._argparser.add_argument_group(
                            self.closure_cls._current_group_name,
                            description=self.closure_group_description
                            if self.closure_group_description is not None
                            else self.closure_cls._current_group_description)
                    arg_group = self.closure_cls._name_to_group[self.closure_cls._current_group_name]

                # Handle alias management
                if decorated_method.__name__ in self.closure_cls._alias_to_name \
                        or any(a in self.closure_cls._alias_to_name for a in aliases):
                    raise SyntaxError(f"[E]rror: name redefinition for {repr(decorated_method.__name__)} "
                                      f"with aliases = {repr(aliases)}.")

                argparse_kwargs = dict(help=decorated_method.__doc__)
                alias_with_dashes = [f"--{decorated_method.__name__}"]
                for a in aliases:
                    if not a.strip():
                        raise SyntaxError(f"Cannot define empty aliases: {repr(a)}")
                    if len(a) == 1:
                        alias_with_dashes.append(f"-{a}")
                    else:
                        alias_with_dashes.append(f"--{a}")
                alias_with_dashes = sorted(set(alias_with_dashes), key=len)

                argparse_kwargs.update(**kwargs)

                try:
                    arg_group.add_argument(*alias_with_dashes, **argparse_kwargs)
                except argparse.ArgumentError:
                    pass

                for alias in itertools.chain((decorated_method.__name__,),
                                             (a.replace("-", "") for a in alias_with_dashes)):
                    self.closure_cls._alias_to_name[alias] = decorated_method.__name__
                    self.closure_cls._name_to_setter[alias] = decorated_method

                # # Purposefully returning None so that properties are only accessed through the base class protocol
                # return None

                return decorated_method

        return PropertySetterWrapper()

    def update(self, other: Mapping[str, Any], trigger_events: bool = False) -> None:
        """Update self with other, using None value items from other's `items()` method.

        :param other: dict-like object with key-value pairs to be used to update self.
        :param trigger_events: if True, the setter functions are used to assign any items found.
          If alse, self's attributes are updated directly without using those methods.
        """

        if trigger_events:
            for k, v in other.items():
                if v is not None:
                    self.__setattr__(k, v)
        else:
            for k, v in other.items():
                if v is not None:
                    self._name_to_property[k] = v

    def print_help(self) -> None:
        return self._argparser.print_help()

    def items(self) -> ItemsView[str, Any]:
        return self._name_to_property.items()

    def __getattribute__(self, item: str) -> Any:
        """After initialization, attributes are handled as properties.
        """
        if object.__getattribute__(self, "_custom_attribute_handler_active") is False:
            return object.__getattribute__(self, item)
        else:
            try:
                alias_to_name = object.__getattribute__(self, "_alias_to_name")
                name_to_property = object.__getattribute__(self, "_name_to_property")
                name = alias_to_name[item]
                return name_to_property[name]
            except KeyError:
                return object.__getattribute__(self, item)

    def __setattr__(self, key: str, value: Any) -> None:
        """After initialization, attributes are handled as properties.
        """
        if not object.__getattribute__(self, "_custom_attribute_handler_active"):
            object.__setattr__(self, key, value)
        else:
            alias_to_name = object.__getattribute__(self, "_alias_to_name")
            name_to_setter = object.__getattribute__(self, "_name_to_setter")
            name_to_property = object.__getattribute__(self, "_name_to_property")
            try:
                name = alias_to_name[key]
                assert name in name_to_setter
                assert name in name_to_property
                r = name_to_setter[name](self, value)
                name_to_property[name] = r if r is not None else value
            except KeyError:
                # Setting an entirely new property
                if not key.startswith("_"):
                    suggestion = difflib.get_close_matches(key, list(name_to_property), n=1, cutoff=0.8)
                    if suggestion:
                        _write_stderr(f"Warning: options.{key} is a new attribute, not an enb option. "
                                      f"Did you mean {suggestion[0]!r}?")
                alias_to_name[key] = key
                name_to_property[key] = value
                name_to_setter[key] = lambda a, b: b

    def __iter__(self) -> Iterator[str]:
        return self._name_to_property.__iter__()

    def __str__(self) -> str:
        return f"Options({str(self._name_to_property)})"

    def __repr__(self) -> str:
        return f"Options({repr(self._name_to_property)})"


def property_class(base_option_cls: type[SingletonCLI]) -> Callable[[C], C]:
    """Decorator for classes solely intended to define new properties to base_option_cls.

    Decorated classes can still make use of @base_option_cls.property normally. Properties defined like that
    are regrouped into the appropriate argument groups.

    Any non decorated method that accepts exactly one argument is assumed to be a property with None as default value.

    :param base_option_cls: all properties defined in the decorated class are added or updated in the property
      definition of this class
    """

    def property_assigner_wrapper(decorated_cls: C) -> C:
        # Process all defined methods and update base_option_cls' parsers and setters as necessary.
        for method_name, method in decorated_cls.__dict__.items():
            # Silently ignore any method not intended to be a property
            if not callable(method) or method_name.startswith("__"):
                continue
            assert method_name == method.__name__, (method_name, method.__name__)

            # Make sure that all methods in @property_class classes are well defined
            try:
                base_option_cls.assert_setter_signature(method)
            except SyntaxError as ex:
                raise SyntaxError(f"Class {decorated_cls} decorated with @{property_class.__name__} "
                                  f"contains method {repr(method.__name__)} with invalid signature. All methods "
                                  f"should either be valid property setters with (self, value) arguments "
                                  f"or have a name beginning with '__'.") from ex

            # Update an existing property or create it from scratch depending on whether
            # the user had decorated the property method.
            for action in base_option_cls._argparser._actions:
                if method_name in [s.replace("-", "") for s in action.option_strings]:
                    # Remove the option from the parser entirely
                    remove_argparse_action(base_option_cls._argparser, action)

                    # Add to an existing or new group
                    try:
                        group = base_option_cls._name_to_group[split_camel_case(decorated_cls.__name__)]
                    except KeyError:
                        group = base_option_cls._argparser.add_argument_group(
                            split_camel_case(decorated_cls.__name__),
                            description=decorated_cls.__doc__)
                        base_option_cls._name_to_group[split_camel_case(decorated_cls.__name__)] = group
                    group._add_action(action)
                    group.description = decorated_cls.__doc__

                    # Only one matching property should exist
                    break
            else:
                # The method was not decorated, adding it like this should suffice
                base_option_cls.property(group_name=split_camel_case(base_option_cls.__name__),
                                         group_description=decorated_cls.__doc__)(method)
                # previous_action = None
                pass

        base_option_cls._current_group_description = decorated_cls.__doc__

        return decorated_cls

    return property_assigner_wrapper
