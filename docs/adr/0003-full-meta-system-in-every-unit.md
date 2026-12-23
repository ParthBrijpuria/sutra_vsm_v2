# Every unit gets the full S2–S5, hard-coded

In v1, every unit, including each child created by a split, gets its own complete meta-system (S2, S3, S3*, S4, S5). This is a deliberate departure from the cheaper design of creating S4/S5 only when a sub-unit needs them, because that need is hard to define or measure. Hard-coding the full meta-system keeps the recursion faithful to the VSM and makes the behaviour predictable while the prototype is built. The cost is mitigated by implementing S2 mostly as code and by using cheaper models for lower-stakes roles.
