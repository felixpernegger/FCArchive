module

public import FormalConjecturesUtil

/-! Fixture: the answer is an `opaque` constant, an uninterpreted unknown with no `sorry`.
Must be rejected. -/

@[expose] public section

namespace Fixture

opaque opaque_q.answer : ℕ

@[category research solved, question value, AMS 11]
theorem opaque_q : 2 + 2 = opaque_q.answer := by
  sorry

end Fixture
