"""Build the native extension for this Python 3 interpreter, for the tests.

The game loads the x86 CPython 2.7 build (tools/build_math_batch_native.sh).
The client tests run on Python 3 and call this host build of the same native
sources (tests/native_host.py); they keep no Python implementation and no
recorded answer of a native operation.

Usage: python tools/build_native_test_extension.py [--output PATH]
The C++ compiler is $CXX, or g++.
"""
import argparse
import os
import re
import subprocess
import sys
import sysconfig


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = 'offline_math_batch_native'


def sources():
    """The shipping build's own source list."""
    path = os.path.join(ROOT, 'tools', 'build_math_batch_native.sh')
    with open(path, encoding='utf-8') as stream:
        found = re.findall(r'"\$PORT_ROOT/(native/[A-Za-z0-9_]+\.cpp)"',
                           stream.read())
    if not found:
        raise SystemExit('no native sources found in %s' % path)
    return [os.path.join(ROOT, *name.split('/')) for name in found]


def default_output():
    return os.path.join(ROOT, 'build', 'native-test',
                        NAME + sysconfig.get_config_var('EXT_SUFFIX'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default=default_output())
    args = parser.parse_args()
    if sys.version_info[0] < 3:
        parser.error('build the test extension with the Python 3 test interpreter')
    output = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(output), exist_ok=True)
    paths = sysconfig.get_paths()
    # The same language and floating-point flags as the CI conformance build.
    command = [os.environ.get('CXX', 'g++'), '-std=c++17', '-O3', '-shared',
               '-pthread', '-DWOT_HOST_PYTHON', '-fno-fast-math',
               '-ffp-contract=off', '-fno-builtin-sin', '-fno-builtin-cos',
               '-fno-builtin-pow', '-fno-builtin-hypot', '-fno-builtin-fmod',
               '-I' + paths['include'], '-I' + paths['platinclude']]
    if os.name == 'nt':
        # MinGW-w64: link the interpreter's own DLL and no MinGW runtime DLL.
        library = os.path.join(sys.base_prefix,
                               'python%d%d.dll' % sys.version_info[:2])
        if sys.maxsize > 2 ** 32:
            command.append('-DMS_WIN64')
        command += ['-static', '-static-libgcc', '-static-libstdc++']
        command += sources() + [library]
    else:
        command += ['-fPIC'] + sources()
    command += ['-o', output]
    subprocess.check_call(command)
    print(output)


if __name__ == '__main__':
    main()
