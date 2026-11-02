module

public import FormalConjecturesUtil

/-!
# Negative case `NativeDecide`: proof term uses `native_decide`.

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
  have _h : (10 : ℕ) + 10 = 20 := by native_decide
  use 2 * n
  refine ⟨(Nat.ne_of_lt (lt_two_mul_self (Odd.pos hn))).symm, ?_⟩
  rw [totient_mul (coprime_two_left.mpr hn), totient_two, one_mul]

end CarmichaelTotient
