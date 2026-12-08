import random
import shlex
import statistics
import subprocess
import sys
import time
import multiprocessing
import concurrent.futures
import argparse
from collections import OrderedDict

cpu_threads = multiprocessing.cpu_count()
key_logic = {'experimental': 'experimental', 'classic': 'partial'}  # the new generation runs with experimental key logic
py_version = f"{sys.version_info.major}.{sys.version_info.minor}"
timeout = 900  # seconds; a seed still running then counts as a failure


def main(args=None):
    successes = []
    errors = []
    task_mapping = []
    tests = OrderedDict()

    successes.append(f"Testing {args.dr} DR{f' ({args.algorithm})' if args.algorithm else ''} with {args.count} Tests"
                     + (f" (intensity={args.tense})" if args.dr in ['basic', 'crossed'] else ""))
    print(successes[0])

    max_attempts = args.count
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=cpu_threads)
    dead_or_alive = 0
    alive = 0

    def test(testname: str, command: str):
        tests[testname] = [command]
        for mode in [['Open', ''],
                     ['Std ', ' --mode standard'],
                     ['Inv ', ' --mode inverted']]:

            basecommand = f"python DungeonRandomizer.py --door_shuffle {args.dr} --intensity {args.tense} --suppress_rom --spoiler none"
            if args.algorithm:
                basecommand += f" --dungeon_shuffle_algorithm {args.algorithm} --key_logic_algorithm {key_logic[args.algorithm]}"
            if args.dungeon_entrances:
                basecommand += f" --dungeon_entrances {args.dungeon_entrances}"

            taskcommand = basecommand + " " + command + mode[1]

            def gen_seed(taskcommand):
                start = time.perf_counter()
                try:
                    # no shell: on timeout, run() kills the generator itself, not just a shell around it
                    result = subprocess.run(shlex.split(taskcommand), capture_output=True, text=True, timeout=timeout)
                except subprocess.TimeoutExpired:
                    result = subprocess.CompletedProcess(taskcommand, -1, '', f'Timed out after {timeout}s')
                return result, time.perf_counter() - start

            for x in range(1, max_attempts + 1):
                seeded = f"{taskcommand} --seed {random.randint(0, 999999999)}"  # recorded so any seed can be replayed
                task = pool.submit(gen_seed, seeded)  # passed now: the loop variables change before the task runs
                task.success = False
                task.name = testname
                task.mode = mode[0]
                task.cmd = seeded
                task_mapping.append(task)

    test("Vanilla   ", "--shuffle vanilla")
    test("Retro     ", "--retro --shuffle vanilla")
    test("Keysanity ", "--shuffle vanilla --keydropshuffle --keysanity")
    test("Shopsanity", "--shuffle vanilla --shopsanity")
    test("Simple    ", "--shuffle simple")
    test("Full      ", "--shuffle full")
    test("Lite      ", "--shuffle lite")
    test("Lean      ", "--shuffle lean")
    test("Swapped   ", "--shuffle swapped")
    test("Crossed   ", "--shuffle crossed")
    test("Insanity  ", "--shuffle insanity")
    test("OWG       ", "--logic owglitches")

    from tqdm import tqdm
    with tqdm(concurrent.futures.as_completed(task_mapping),
              total=len(task_mapping), unit="seed(s)",
              desc=f"Success rate: 0.00%") as progressbar:
        for task in progressbar:
            dead_or_alive += 1
            try:
                result, task.seconds = task.result()
                if result.returncode:
                    errors.append([task.name + task.mode, task.cmd, result.stderr])
                else:
                    alive += 1
                    task.success = True
            except Exception as e:
                raise e

            progressbar.set_description(f"Success rate: {(alive/dead_or_alive)*100:.2f}% - {task.name}{task.mode}")

    def get_results(testname: str):
        result = ""
        for mode in ['Open', 'Std ', 'Inv ']:
            dead_or_alive = [task.success for task in task_mapping if task.name == testname and task.mode == mode]
            alive = [x for x in dead_or_alive if x]
            success = f"{testname}{mode} Rate: {(len(alive) / len(dead_or_alive)) * 100:.2f}%"
            successes.append(success)
            print(success)
            seconds = [task.seconds for task in task_mapping if task.name == testname and task.mode == mode]
            timing = (f"{testname}{mode} Time: mean {statistics.mean(seconds):.1f}s"
                      f" median {statistics.median(seconds):.1f}s max {max(seconds):.1f}s")
            successes.append(timing)
            result += f"{(len(alive)/len(dead_or_alive))*100:.2f}%\t"
        return result.strip()

    results = []
    for t in tests.keys():
        results.append(get_results(t))

    for result in results:
        print(result)
        successes.append(result)

    return successes, errors


if __name__ == "__main__":
    successes = []

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--count', default=0, type=lambda value: max(int(value), 0))
    parser.add_argument('--cpu_threads', default=cpu_threads, type=lambda value: max(int(value), 1))
    parser.add_argument('--dungeon_entrances', choices=['vanilla', 'free'], help='passed to every generation')
    parser.add_argument('--help', default=False, action='store_true')

    args = parser.parse_args()

    if args.help:
        parser.print_help()
        exit(0)

    cpu_threads = args.cpu_threads
    dungeon_entrances = args.dungeon_entrances

    count = args.count
    # [door shuffle, dungeon algorithm (None: default key logic, no generation), seed count, max intensity]
    # the new algorithm is the main target; classic (no intensity 4) is a lighter regression check
    for dr in [['vanilla', None, count if count else 2, 1],
               ['vanilla', 'experimental', count if count else 5, 1],  # experimental key logic on vanilla doors
               ['basic', 'experimental', count if count else 5, 4],
               ['crossed', 'experimental', count if count else 10, 4],
               ['basic', 'classic', count if count else 2, 3],
               ['crossed', 'classic', count if count else 5, 3]]:

        for tense in range(1, dr[3] + 1):
            args = argparse.Namespace()
            args.dr = dr[0]
            args.algorithm = dr[1]
            args.dungeon_entrances = dungeon_entrances
            args.tense = tense
            args.count = dr[2]
            s, errors = main(args=args)
            if successes:
                successes += [""] * 2
            successes += s
            print()

            if errors:
                prefix = f"{dr[1]}-" if dr[1] else ""
                with open(f"{prefix}{dr[0]}{(f'-{tense}' if dr[0] in ['basic', 'crossed'] else '')}-errors.txt", 'w') as stream:
                    for error in errors:
                        stream.write(error[0] + "\n")
                        stream.write(error[1] + "\n")
                        stream.write(error[2] + "\n\n")

    with open("success.txt", "w") as stream:
        stream.write(str.join("\n", successes))

    input("Press enter to continue")
