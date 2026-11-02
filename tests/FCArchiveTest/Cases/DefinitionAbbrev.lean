module

public import FormalConjecturesUtil

/-!
# Negative case `DefinitionAbbrev`: FC-local `def` turned into `abbrev` (only reducibility hints differ).

Derived from the solution for Carmichael's totient function conjecture (`FormalConjectures/Wikipedia/CarmichaelTotient.lean`)

FC-local definitions are copied verbatim from FC at the pinned commit.
-/

@[expose] public section

universe u v

open Nat

namespace CarmichaelTotient

/-- Natural number $n$ for which there exists a $m ≠ n$ with $φ(m) = φ(n)$ -/
abbrev CarmichaelTotientFor (n : ℕ) : Prop := ∃ m : ℕ, m ≠ n ∧ φ m = φ n

/-- For every odd number $n$, $φ(2n) = φ(n)$ -/
theorem carmichealTotientFor_odd {n : ℕ} (hn : Odd n) : CarmichaelTotientFor n := by
  use 2 * n
  refine ⟨(Nat.ne_of_lt (lt_two_mul_self (Odd.pos hn))).symm, ?_⟩
  rw [totient_mul (coprime_two_left.mpr hn), totient_two, one_mul]

end CarmichaelTotient
