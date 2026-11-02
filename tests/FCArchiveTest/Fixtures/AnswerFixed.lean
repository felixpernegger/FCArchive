module

public import FormalConjecturesUtil

/-! Fixture (stands in for an FC problem file): a value question whose answer is fixed.
Control case: `fc_check` must accept it. -/

@[expose] public section

namespace Fixture

def fixed_q.answer : ℕ := 4

@[category research solved, question value, AMS 11]
theorem fixed_q : 2 + 2 = fixed_q.answer := by
  sorry

end Fixture
