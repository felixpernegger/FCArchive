module

public import FCArchiveTest.Cases.Support.AxiomLemma

/-!
# Negative case `AxiomViaLemma`: proof goes through a helper lemma that uses a custom axiom.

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
  exact ⟨2 * n, (Nat.ne_of_lt (lt_two_mul_self (Odd.pos hn))).symm, ArchiveTestSupport.totient_two_mul hn⟩

end CarmichaelTotient
