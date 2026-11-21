"""Final installed-package verification; all evidence is separate from Phase 12."""

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from time import perf_counter
import zipfile

from .phase12 import ROOT,digest,source,write,hardware

OUTPUT=ROOT/"benchmarks/phase13"
DATA=ROOT/"datasets/phase13"
CHECKS=DATA/"checks"


def prepare():
    from chronos_nexus.datasets import DatasetConfig,generate
    CHECKS.mkdir(parents=True,exist_ok=True)
    for name,pattern in (("tests","*.py"),("benchmarks","*.py"),("examples","*.json")):
        target=CHECKS/name; target.mkdir(exist_ok=True)
        for path in (ROOT/name).glob(pattern): shutil.copy2(path,target/path.name)
    assert not (CHECKS/"chronos_nexus").exists()
    cases={}
    for i,topology in enumerate(("connected","disconnected","bottleneck")):
        config=DatasetConfig(12,36,6,4,12,8,seed=13001+i,event_seed=23001+i,
            topology=topology,shortages=i>0,tight_deadlines=i==2)
        folder=DATA/"inputs"/topology
        if not folder.exists(): generate(folder,config)
        manifest=json.loads((folder/"manifest.private.json").read_text())
        for name,details in manifest["files"].items(): assert digest(folder/name)==details["sha256"]
        assert manifest["config"]==asdict(config)
        frozen=OUTPUT/"fixtures"/topology; frozen.mkdir(parents=True,exist_ok=True)
        for path in folder.iterdir(): shutil.copy2(path,frozen/path.name)
        cases[topology]=manifest
    write(OUTPUT/"inputs.json",cases)
    print("Prepared new-seed fixtures and tests/examples without a source package.",flush=True)


def environment():
    env=dict(os.environ,PYTHONHASHSEED="0",PYTHONNOUSERSITE="1")
    for name in ("PYTHONPATH","PYTHONHOME","PYTHONSTARTUP"): env.pop(name,None)
    return env


def invoke(python,name,args,expected=(0,),*,timeout=60):
    destination=OUTPUT/name; destination.mkdir(parents=True,exist_ok=True)
    if (destination/"record.json").exists():
        raise SystemExit(f"Preserve existing evidence before repeating: {destination}")
    command=[str(python),"-I","-m","chronos_nexus",*map(str,args)]
    start=perf_counter()
    try:
        child=subprocess.run(command,cwd=CHECKS,env=environment(),text=True,capture_output=True,
            timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
        code,out,err=child.returncode,child.stdout,child.stderr
    except subprocess.TimeoutExpired as exc:
        code,out,err=124,str(exc.stdout or ""),str(exc)
    elapsed=perf_counter()-start
    (destination/"stdout.txt").write_text(out,encoding="utf-8")
    (destination/"stderr.txt").write_text(err,encoding="utf-8")
    result_path=destination/"result.json"
    record=dict(command=command,cwd=str(CHECKS),exit_code=code,expected=list(expected),
        passed=code in expected and "Traceback" not in err,process_seconds=elapsed,source_sha256=source()["sha256"])
    if result_path.exists():
        from chronos_nexus.io import load,to_data
        from chronos_nexus.output import Result
        result=load(result_path,Result)
        raw=to_data(result)
        record.update(status=result.status,statistics=raw["statistics"],score_components=raw["score_components"],
            diagnostics=raw["diagnostics"],runtime=raw["runtime_statistics"],
            control=json.loads(Path(str(result_path)+".control.json").read_text()))
        record["passed"] &= not any("rejected plan:" in d for d in result.diagnostics)
    write(destination/"record.json",record)
    print(f"{name}: exit={code}, expected={expected}, {elapsed:.3f}s",flush=True)
    return record


def verify(python):
    python=python.resolve()
    prepare()
    inspection=subprocess.run([str(python),"-I","-c",
        "import chronos_nexus,sys,site,json,importlib.metadata as m; "
        "print(json.dumps(dict(version=chronos_nexus.__version__,module=chronos_nexus.__file__,"
        "prefix=sys.prefix,python=sys.version,user_site=site.ENABLE_USER_SITE,"
        "packages={d.metadata['Name']:d.version for d in m.distributions()})))"],
        cwd=CHECKS,env=environment(),text=True,capture_output=True,check=True)
    details=json.loads(inspection.stdout)
    assert Path(details["module"]).resolve().is_relative_to(Path(details["prefix"]).resolve())
    assert details["user_site"] is False
    packages=set(map(str.lower,details["packages"]))
    assert {"pip","chronos-nexus"} <= packages <= {"pip","chronos-nexus","setuptools"},details["packages"]
    write(OUTPUT/"environment.json",details)
    executable=python.parent/("chronos-nexus.exe" if os.name=="nt" else "chronos-nexus")
    entry=subprocess.run([str(executable),"--version"],cwd=CHECKS,env=environment(),text=True,capture_output=True,check=True)
    write(OUTPUT/"console-entry.json",dict(command=[str(executable),"--version"],stdout=entry.stdout,exit_code=entry.returncode))
    rows=[]
    minimal=CHECKS/"examples/minimal.json"
    for name,args in (("version",["--version"]),("validate",["validate",minimal]),
        ("inspect",["inspect",minimal]),("normalize",["normalize",minimal,CHECKS/"normalized.json"]),
        ("normalized-validate",["validate",CHECKS/"normalized.json"])):
        rows.append(invoke(python,name,args))
    for algorithm in ("dijkstra","astar","pareto","bounded"):
        rows.append(invoke(python,"route-"+algorithm,["route",minimal,"supply","ship","--algorithm",algorithm]))
    for policy,mode in (("baseline","process"),("greedy","process"),("hybrid","process"),("adaptive","process"),("adaptive","cooperative")):
        name="minimal-"+policy+"-"+mode
        rows.append(invoke(python,name,["simulate",minimal,OUTPUT/name/"result.json","--scheduler",policy,
            "--limits",mode,"--horizon",60,"--planning-horizon",60,"--run-seconds",20,"--planning-seconds",1]))
    for i,case in enumerate(("connected","disconnected","bottleneck")):
        for policy in ("greedy","hybrid","adaptive"):
            name=case+"-"+policy
            rows.append(invoke(python,name,["simulate",DATA/"inputs"/case,OUTPUT/name/"result.json",
                "--scheduler",policy,"--horizon",180,"--planning-horizon",120,"--run-seconds",30,
                "--planning-seconds",.5,"--memory-mib",512,"--outcome-seed",33001+i,"--planner-seed",43001+i],expected=(0,3)))
    oversized=CHECKS/"oversized.json"; oversized.write_text(" "*(2*2**20),encoding="ascii")
    digit_limit=CHECKS/"digit-limit.json"; digit_limit.write_text('{"planet_count":'+"1"*5000+'}',encoding="ascii")
    malformed=CHECKS/"duplicate.json"; malformed.write_text('{"x":1,"x":2}',encoding="ascii")
    for name,input_path,flags,expected in (
        ("startup-time-limit",minimal,["--run-seconds",.001],(3,)),
        ("parent-memory-limit",minimal,["--memory-mib",.001],(3,)),
        ("raw-input-limit",oversized,["--limits","cooperative","--memory-mib",1],(3,)),
        ("invalid-planning-limit",minimal,["--planning-seconds","nan"],(2,)),
        ("invalid-integer",digit_limit,[],(2,)),
        ("invalid-duplicate",malformed,[],(2,))):
        rows.append(invoke(python,name,["simulate",input_path,OUTPUT/name/"result.json",*flags],expected=expected))
    summary=dict(environment=details,source=source(),rows=rows,checks=len(rows),passed=sum(r["passed"] for r in rows),
        scope="Sequential fresh installed CLI processes; new generator seeds, not a hidden competition or statistical benchmark.")
    write(OUTPUT/"verification.json",summary)
    if not all(r["passed"] for r in rows): raise SystemExit("Verification failures retained; inspect records")


def repeat_case(python,case):
    """Retain the entire old three-policy block before a disclosed repeat."""
    python=python.resolve()
    prepare()
    i=("connected","disconnected","bottleneck").index(case)
    archive=OUTPUT/"archive"/(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")+"-"+case)
    archive.mkdir(parents=True)
    policies=("greedy","hybrid","adaptive")
    for policy in policies:
        current=(OUTPUT/(case+"-"+policy)).resolve()
        target=(archive/current.name).resolve()
        assert current.is_relative_to(OUTPUT.resolve()) and target.is_relative_to(OUTPUT.resolve())
        if not (current/"record.json").exists(): raise SystemExit(f"Missing original block: {current}")
        shutil.move(str(current),str(target))
    rows=[]
    for policy in policies:
        name=case+"-"+policy
        rows.append(invoke(python,name,["simulate",DATA/"inputs"/case,OUTPUT/name/"result.json",
            "--scheduler",policy,"--horizon",180,"--planning-horizon",120,"--run-seconds",30,
            "--planning-seconds",.5,"--memory-mib",512,"--outcome-seed",33001+i,"--planner-seed",43001+i],expected=(0,3)))
    write(OUTPUT/(case+"-repeat.json"),dict(archive=str(archive.relative_to(ROOT)),source=source(),rows=rows,
        checks=len(rows),passed=sum(r["passed"] for r in rows),
        scope="Whole input block repeated after a disclosed interruption; original attempt remains in verification.json and archive."))
    if not all(r["passed"] for r in rows): raise SystemExit("Repeat failures retained; inspect records")


def unit(python):
    prepare()
    command=[str(python.resolve()),"-I","-m","unittest","discover","-s","tests","-t",".","-v"]
    start=perf_counter()
    with (OUTPUT/"installed-tests.txt").open("w",encoding="utf-8") as log:
        child=subprocess.run(command,cwd=CHECKS,env=environment(),stdout=log,stderr=subprocess.STDOUT,
            text=True,timeout=180,creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
    write(OUTPUT/"installed-tests.json",dict(command=command,cwd=str(CHECKS),exit_code=child.returncode,
        seconds=perf_counter()-start,source=source(),source_package_present=(CHECKS/"chronos_nexus").exists()))
    print((OUTPUT/"installed-tests.txt").read_text(encoding="utf-8")[-800:])
    if child.returncode: raise SystemExit(child.returncode)


def audit(python):
    from chronos_nexus.io import load
    from chronos_nexus.output import Result,METRIC_NAMES
    current=source()
    command=[str(python.resolve()),"-I","-c",
        "import chronos_nexus,hashlib,json; from pathlib import Path; "
        "p=Path(chronos_nexus.__file__).parent; "
        "print(json.dumps({('chronos_nexus/'+f.name):hashlib.sha256(f.read_bytes()).hexdigest() "
        "for f in sorted(p.glob('*.py'))}))"]
    installed=json.loads(subprocess.run(command,cwd=CHECKS,env=environment(),capture_output=True,text=True,check=True).stdout)
    assert installed==current["files"],"Installed source differs from the audited checkout"
    historical=json.loads((OUTPUT/"phase12-source.json").read_text())
    assert digest(OUTPUT/"phase12-source.zip")==historical["archive_sha256"]
    with zipfile.ZipFile(OUTPUT/"phase12-source.zip") as archive:
        for name,expected in historical["source"]["files"].items():
            assert hashlib.sha256(archive.read(name)).hexdigest()==expected
    results=[]
    for path in sorted(OUTPUT.rglob("result.json")):
        result=load(path,Result)
        assert set(result.statistics)==set(METRIC_NAMES)
        assert not any("rejected plan:" in d for d in result.diagnostics)
        results.append(dict(path=str(path.relative_to(ROOT)),sha256=digest(path),status=result.status))
    latest=[json.loads(p.read_text()) for p in sorted(OUTPUT.glob("*/record.json"))]
    assert len(latest)==29 and all(r["passed"] for r in latest)
    original=json.loads((OUTPUT/"verification.json").read_text())
    repeats=[json.loads(p.read_text()) for p in OUTPUT.glob("*-repeat.json")]
    attempts=original["rows"]+[r for repeat in repeats for r in repeat["rows"]]
    unit_counts={}
    for filename in ("workspace-tests.txt","installed-tests.txt"):
        log=(OUTPUT/filename).read_text(encoding="utf-8")
        match=re.search(r"Ran (\d+) tests in ([\d.]+)s",log)
        assert match and log.rstrip().endswith("OK"),filename
        unit_counts[filename]=dict(tests=int(match[1]),seconds=float(match[2]),sha256=digest(OUTPUT/filename))
    links=[]
    for target in re.findall(r"\]\(([^)]+)\)",(ROOT/"README.md").read_text(encoding="utf-8")):
        if target.startswith(("https://","http://","#")): continue
        path=ROOT/target.split("#")[0]
        assert path.exists() or path==OUTPUT/"audit.json",f"Broken README link: {target}"
        links.append(target)
    checks=[]
    for cmd in ([sys.executable,"-m","compileall","-q","chronos_nexus","benchmarks","tests"],
                ["git","diff","--check"]):
        completed=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True)
        checks.append(dict(command=cmd,exit_code=completed.returncode,stdout=completed.stdout,stderr=completed.stderr))
        assert completed.returncode==0,checks[-1]
    write(OUTPUT/"audit.json",dict(hardware=hardware(),source=current,installed_source_matches=True,
        historical_source_verified=historical["source"]["sha256"],tests=unit_counts,
        checks=checks,readme_links_checked=len(links),readme_sha256=digest(ROOT/"README.md"),
        current_distinct_cli_checks=len(latest),current_distinct_passes=sum(r["passed"] for r in latest),
        recorded_attempts=len(attempts),expected_attempts=sum(r["passed"] for r in attempts),
        failed_attempts=[r for r in attempts if not r["passed"]],results=results,
        packaging_receipt="Distribution hashes are recorded separately after packaging in package.json to avoid self-referential archive hashes."))
    print(f"Audited {len(results)} results, {len(latest)} latest CLI cases, installed source, tests and README links.")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("prepare","verify","unit","repeat","audit"))
    parser.add_argument("--case",choices=("connected","disconnected","bottleneck"),default="disconnected")
    parser.add_argument("--python",type=Path,default=DATA/"runtime-env"/("Scripts/python.exe" if os.name=="nt" else "bin/python"))
    args=parser.parse_args()
    if args.action=="prepare": prepare()
    elif args.action=="verify": verify(args.python)
    elif args.action=="repeat": repeat_case(args.python,args.case)
    elif args.action=="audit": audit(args.python)
    else: unit(args.python)


if __name__=="__main__": main()
