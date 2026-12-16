# Yerel planların yedeği (2026-12-16)

`main`'de gitignore'da olan planlar ve yol haritası. **Bu branch'i `main`'e merge etme.** Kendiliğinden güncellenmez.

Yeni bir klonda geri yüklemek için, `main` üzerindeyken:

```
git fetch origin
git restore --overlay --source origin/backup/local-plans --worktree -- docs
```

`--overlay` şart: onsuz komut `docs` içindeki diğer dosyaları siler. İlk commit mesajındaki komutta bu eksik, onu kullanma.

`docs/execplans/archive/HANDOFF.md` içindeki bir poliçe numarası yedekten çıkarıldı.
