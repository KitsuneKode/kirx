### Fixed

- **Typing in a Rex pane on a far machine keeps up with you.** kirX waited for the answer to one key before it sent the next, so Return
  after a fast line took almost two trips to the machine. Keys now go out at once, in the order you typed them. On a machine 450 ms away
  the answer comes after 451 ms, as in plain `ssh`, where it took 752 before, and a paste of 100 KB takes 2.3 s in place of 12. If the
  connection drops, kirX still never types a key twice and still tells you when your last keys may not have arrived.
