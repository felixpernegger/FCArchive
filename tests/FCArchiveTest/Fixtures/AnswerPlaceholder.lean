module

public import FormalConjecturesUtil

/-! Fixture: a solved value question whose answer is still `sorry`. Must be rejected. -/

@[expose] public section

namespace Fixture

def placeholder_q.answer : ℕ := sorry

@[category research solved, question value, AMS 11]
theorem placeholder_q : 2 + 2 = placeholder_q.answer := by
  sorry

end Fixture
