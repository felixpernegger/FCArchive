import FormalConjecturesUtil.Attributes.Basic

/-!
# `fc_check`: trusted Lean-level checks on FC declarations

Usage: `lake exe fc_check [--problem-root <Name>] <FC module> <declaration>...`

`--problem-root` (default `FormalConjectures`) exists only so that trusted test fixtures can
stand in for FC problem modules.

For every declaration, checks against the pinned FC (invariants 1 and 5 in `CLAUDE.md`):
- it exists and is declared in exactly `<FC module>`, which is an FC problem module;
- it is a theorem;
- no `sorryAx`, no `answer` annotation, and no problem-module `axiom` or `opaque` (an
  uninterpreted unknown) is reachable from its *type* through problem-module constants
  (Mathlib and FC's Util/ForMathlib are not traversed);
- it is not a `@[question]` (of either kind) still categorised `research open`.

Prints one JSON object on stdout. Exit code 0 if every declaration passes, 1 if any fails, 2 on
usage or import errors. Only ever imports FC modules (trusted), never archive solutions.
-/

open Lean ProblemAttributes

namespace FCCheck

/-- FC problem modules live under the root `FormalConjectures` (not `FormalConjecturesUtil` or
`FormalConjecturesForMathlib`, whose roots are different names). -/
def isProblemModule (root m : Name) : Bool := m.getRoot == root

def moduleOf? (env : Environment) (c : Name) : Option Name :=
  env.getModuleIdxFor? c |>.map fun idx => env.header.moduleNames[idx.toNat]!

def hasAnswerMData (e : Expr) : Bool :=
  (e.find? fun | .mdata m _ => m.contains `answer | _ => false).isSome

/-- Constants mentioned by a constant's type and, for FC-local declarations, its value
(and the constructors / recursors of an inductive). -/
def deps (info : ConstantInfo) : Array Expr :=
  let vals := match info with
    | .defnInfo v => #[v.value]
    | .thmInfo v => #[v.value]
    | .opaqueInfo v => #[v.value]
    | _ => #[]
  #[info.type] ++ vals

structure Walk where
  visited : NameSet := {}
  /-- Paths `root → … → c` along which `sorryAx` was reached. -/
  sorryPaths : Array (List Name) := #[]
  answerAt : Array Name := #[]
  /-- Problem-module `axiom`s and `opaque`s reachable from the statement. -/
  unknowns : Array Name := #[]

/-- Walk FC problem-module constants reachable from `e`, recording `sorryAx` and `answer`. -/
partial def walk (env : Environment) (root : Name) (path : List Name) (e : Expr) :
    StateM Walk Unit := do
  if hasAnswerMData e then
    modify fun s => { s with answerAt := s.answerAt.push (path.headD .anonymous) }
  for c in e.getUsedConstants do
    if c == ``sorryAx then
      modify fun s => { s with sorryPaths := s.sorryPaths.push (path.reverse ++ [c]) }
    else if !(← get).visited.contains c then
      modify fun s => { s with visited := s.visited.insert c }
      let some info := env.find? c | continue
      if (moduleOf? env c).any (isProblemModule root) then
        if info matches .axiomInfo _ | .opaqueInfo _ then
          modify fun s => { s with unknowns := s.unknowns.push c }
        for d in deps info do walk env root (c :: path) d
        if let .inductInfo v := info then
          for ctor in v.ctors do walk env root (c :: path) (.const ctor [])

def kindStr : ConstantInfo → String
  | .thmInfo _ => "theorem" | .axiomInfo _ => "axiom" | .defnInfo _ => "def"
  | .opaqueInfo _ => "opaque" | .inductInfo _ => "inductive" | .ctorInfo _ => "constructor"
  | .recInfo _ => "recursor" | .quotInfo _ => "quot"

def checkDecl (env : Environment) (root fcModule decl : Name) : Json := Id.run do
  let mut reasons : Array String := #[]
  let some info := env.find? decl
    | return Json.mkObj [("name", toJson decl.toString), ("ok", false),
        ("reasons", toJson #[s!"declaration '{decl}' does not exist in the pinned FC"])]
  let declModule := moduleOf? env decl
  if declModule != some fcModule then
    reasons := reasons.push s!"declared in {declModule.map (·.toString) |>.getD "?"}, not {fcModule}"
  unless info matches .thmInfo _ do
    reasons := reasons.push s!"is a {kindStr info}, not a theorem"
  let (_, w) := (walk env root [decl] info.type).run {}
  for p in w.sorryPaths do
    reasons := reasons.push s!"answer not fixed: sorryAx reachable from the statement via {p}"
  for c in w.answerAt do
    reasons := reasons.push s!"deprecated answer() annotation in {c}"
  for c in w.unknowns do
    reasons := reasons.push s!"answer not fixed: statement depends on FC-local axiom/opaque {c}"
  let category := (categoryExt.getState env).toArray.find? (·.declName == decl) |>.map (·.category)
  let question := (questionExt.getState env)[decl]?
  if let some k := question then
    if category == some (.research .open) then
      reasons := reasons.push s!"question ({k}) still categorised `research open`; answer not fixed by FC"
  return Json.mkObj [
    ("name", toJson decl.toString),
    ("ok", toJson reasons.isEmpty),
    ("kind", toJson (kindStr info)),
    ("module", toJson (declModule.map (·.toString))),
    ("category", toJson (category.map toString)),
    ("question", toJson (question.map toString)),
    ("reasons", toJson reasons)]

def parseName (s : String) : Option Name :=
  Syntax.decodeNameLit ("`" ++ s)

end FCCheck

open FCCheck in
unsafe def main (args : List String) : IO UInt32 := do
  let (rootStr, args) := match args with
    | "--problem-root" :: r :: rest => (r, rest)
    | _ => ("FormalConjectures", args)
  let some root := parseName rootStr
    | IO.eprintln s!"bad root {rootStr}"; return 2
  let fcModuleStr :: declStrs := args
    | IO.eprintln "usage: fc_check [--problem-root <Name>] <FC module> <declaration>..."; return 2
  let some fcModule := parseName fcModuleStr
    | IO.eprintln s!"bad module name {fcModuleStr}"; return 2
  unless isProblemModule root fcModule do
    IO.eprintln s!"{fcModule} is not an FC problem module"; return 2
  initSearchPath (← findSysroot)
  -- Needed to read FC's attribute extensions. Runs initializers of FC and Mathlib only,
  -- both trusted (pinned); never point this tool at archive modules.
  enableInitializersExecution
  let env ← try importModules #[{ module := fcModule }] {} (loadExts := true)
    catch e => IO.eprintln s!"cannot import {fcModule}: {e}"; return 2
  let mut results := #[]
  for s in declStrs do
    match parseName s with
    | some d => results := results.push (checkDecl env root fcModule d)
    | none => results := results.push (Json.mkObj [("name", toJson s), ("ok", false),
        ("reasons", toJson #["unparsable declaration name"])])
  let ok := results.all fun j => (j.getObjValAs? Bool "ok").toOption == some true
  IO.println (Json.mkObj [("fc_module", toJson fcModule.toString), ("ok", toJson ok),
    ("declarations", Json.arr results)]).pretty
  return if ok then 0 else 1
