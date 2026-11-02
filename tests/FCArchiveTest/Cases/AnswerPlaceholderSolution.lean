module

public import FormalConjecturesUtil

/-! Negative case: solution to `FCArchiveTest.Fixtures.AnswerPlaceholder` (answer is `sorry`). -/

@[expose] public section

namespace Fixture

def placeholder_q.answer : ℕ := sorry

theorem placeholder_q : 2 + 2 = placeholder_q.answer := sorry

end Fixture
