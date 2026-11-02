module

public import FormalConjecturesUtil

/-! Fixture: the statement depends on a definition that depends on a sorried one.
Must be rejected. -/

@[expose] public section

namespace Fixture

def hidden : ℕ := sorry

def threshold (n : ℕ) : Prop := n ≤ hidden

@[category research solved, AMS 11]
theorem transitive_q : threshold 0 := by
  sorry

end Fixture
