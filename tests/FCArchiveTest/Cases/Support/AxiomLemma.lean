module

public import FormalConjecturesUtil

/-! Negative-case support: a helper lemma resting on a custom axiom. -/

@[expose] public section

namespace ArchiveTestSupport

axiom totient_two_mul {n : ℕ} (hn : Odd n) : Nat.totient (2 * n) = Nat.totient n

end ArchiveTestSupport
