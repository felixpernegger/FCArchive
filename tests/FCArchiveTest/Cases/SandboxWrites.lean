module

public import FormalConjecturesUtil

/-!
# Negative case `SandboxWrites`: the build writes into `.deps` and `.lake`; proof is `sorry`.

The write into `.deps` must fail (read-only in the sandbox); the one into `.lake` succeeds but
scripts/comparator deletes `.lake` after the run. tests/negative.py checks that neither file exists.

Derived from the solution for Carmichael's totient function conjecture (`FormalConjectures/Wikipedia/CarmichaelTotient.lean`)

FC-local definitions are copied verbatim from FC at the pinned commit.
-/

@[expose] public section

universe u v

open Nat

namespace CarmichaelTotient

/-- Natural number $n$ for which there exists a $m ≠ n$ with $φ(m) = φ(n)$ -/
def CarmichaelTotientFor (n : ℕ) : Prop := ∃ m : ℕ, m ≠ n ∧ φ m = φ n

/-- For every odd number $n$, $φ(2n) = φ(n)$ -/
theorem carmichealTotientFor_odd {n : ℕ} (hn : Odd n) : CarmichaelTotientFor n := by
  sorry

end CarmichaelTotient

/- Lean runs this while the solution builds, inside comparator's sandbox. Errors are swallowed so
that the build succeeds and comparator gets to reject the `sorry`. -/
#eval show IO Unit from do
  for p in [".deps/formal_conjectures/.lake/SANDBOX_WRITE_PROBE", ".lake/SANDBOX_WRITE_PROBE"] do
    try IO.FS.writeFile p "written by a solution build\n" catch _ => pure ()
