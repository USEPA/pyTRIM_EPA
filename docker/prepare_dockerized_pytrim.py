#!/usr/bin/env python3

import argparse, os, shutil

SEP = os.path.sep

def get_project_base_dir():
    return SEP.join(os.path.abspath(__file__).split(SEP)[0:-2])

def get_docker_dir():
    return get_project_base_dir() + f"{SEP}docker"

def get_temp_dir():
    return get_docker_dir() + f"{SEP}temp"

def copy_application_code_to_temp_dir(src_dir, dest_dir):
    def ignore_dirs(directory, names):
        """
        trim_core/backend/ has a lot of large files that we don't need
        also __pycache__ just in the interest in reducing size a bit
        """
        ignored = set()
        if "__pycache__" in names and os.path.isdir(os.path.join(directory, "__pycache__")):
            ignored.add("__pycache__")

        trim_core_dir = os.path.normcase(os.path.abspath(os.path.join(src_dir, "trim_core")))
        if os.path.normcase(os.path.abspath(directory)) == trim_core_dir:
            ignored.update(
                name for name in ("backend", "classic")
                if name in names and os.path.isdir(os.path.join(directory, name))
            )
        return ignored

    shutil.copytree(src_dir, dest_dir, ignore=ignore_dirs)

def remove_temp_dir(dir_path):
    if os.path.exists(dir_path):
        shutil.rmtree(dir_path)

# thx https://stackoverflow.com/questions/5914627/prepend-line-to-beginning-of-a-file
def line_prepender(filename, lines):
    with open(filename, 'r+') as f:
        content = f.read()
        f.seek(0, 0)
        for line in lines:
            # f.write(line.rstrip('\r\n') + '\n' + content)
            f.write(line.rstrip('\r\n') + '\n')
        f.write(content)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
                        prog='prepare_dockerized_pytrim.py',
                        description='copies application code and Dockerized entrypoint to a temp directory for construction into Docker image')
    parser.add_argument("-q", "--quiet", help="suppress extraneous output", action="store_true")
    args = parser.parse_args()

    # figure out some directories
    print(f"\tPREPARE DOCKERIZED PYTRIM: Setup...")
    proj_base_dir = get_project_base_dir()
    docker_dir = get_docker_dir()
    temp_dir = get_temp_dir()

    # start from scratch
    remove_temp_dir(temp_dir)

    # copy the complete webapp codebase in
    print(f"\tPREPARE DOCKERIZED PYTRIM: Copying application code...")
    copy_application_code_to_temp_dir(f"{proj_base_dir}{SEP}Scripts", temp_dir)
    
    # copy the Dockerized entrypoint in
    print(f"\tPREPARE DOCKERIZED PYTRIM: Copying Dockerized entrypoint...")
    destination = f"{temp_dir}{SEP}docker_entrypoint.py"
    shutil.copy(f"{docker_dir}{SEP}_entrypoint.py", destination)

    # add some comments to the entrypoint to alert people that it is a temp/generated file and any edits
    # will be lost...
    print(f"\tPREPARE DOCKERIZED PYTRIM: Adding anti-edit notice...")
    line_prepender(destination, [
        "# STOP!!!!!!",
        "# This version of the file is temporary and should NOT be edited; it is used in",
        "# building the Docker image and when running within a Docker container.",
        "# If you edit this file, your changes will be lost the next time the Docker image is built/deployed.",
        "# If you need to make changes, edit <BASE_DIR>/docker/_entrypoint.py in the trim-builder repo",
        "# and rebuild/deploy the Docker image.",
        "",
    ])

    if args.quiet is not True:
        print(f"\nAll done! Next steps:\n")
        print(f"\t* Run 'docker build -t <your_tag> .' to rebuild the Docker image.")

        print("")
        print(f"\tIF RUNNING LOCALLY:")
        print(f"\tdocker run --name local_pytrim_dockerized -dit <your_tag>")

        print("")
    else:
        print(f"\tPREPARE DOCKERIZED PYTRIM: Done! docker build can proceed...")
