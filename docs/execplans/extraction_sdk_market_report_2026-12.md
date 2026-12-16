# Extraction kütüphanesi: araştırma raporu ve uygulama planı

Tarih: 2026-12-16. Yerel dosya, git'e girmez.
İncelenen sürümler: bizim `main` (`95f64b8f`), Unstract (`16fcc79b`), LangExtract (`0c2cd083`).

## 1. Kısa sonuç

1. **Genel amaçlı SDK'yı şimdi yapmayalım.** Teknik olarak mümkün, ama isteyen biri yok ve alan kalabalık.
2. **LangExtract'a veya Unstract'a geçmeyelim.** İkisi de bizim sigorta kurallarımızı ve karar mekanizmamızı getirmiyor.
3. **Önce PASS kapısını kapatalım.** Tarihi olmayan bir poliçe bugün inceleme ekranı açılmadan kaydedilebiliyor. Kütüphanenin BLOCK dediği bazı sonuçlar da uygulamada PASS'a dönüyor.
4. **Modeli değiştirmeye hazırlanalım.** Kullandığımız `gemini-3.1-flash-lite` için en erken kapanış tarihi 7 Mayıs 2027.
5. **Asıl değerimizi ölçelim.** Kütüphanemizi "düz Gemini çağrısı + şema + birkaç basit kural" ile hiç karşılaştırmadık.

**Nereden okumalı:** karar için 2, 9.1 ve 11. bölümler yeter. 3-8 araştırma, 9-10 uygulama planı.

## 2. En önemli bulgu: PASS bugün neyi garanti ediyor?

Kütüphaneye Gemini yerine elle hazırlanmış cevaplar verdim. Belge sentetikti ve Gemini'ye istek gitmedi.

| Modelin cevabı | Karar | Doğru mu? |
|---|---|---|
| Belgede olmayan, uydurma poliçe numarası | PASS | Hayır |
| Limit 2.000.000, belgede 1.000.000 | PASS | Hayır |
| Geçerli ama yanlış tarihler | PASS | Hayır |
| 17 karakterli ama yanlış VIN, araçta ve coverage satırında aynı | PASS | Hayır |
| Tarihler hiç yok | PASS | Hayır |
| Tarih yerine anlamsız yazı | PASS | Hayır |
| Sigortalı adı yok | PASS | Hayır |
| Coverage ve araç bölümleri yok | PASS | Hayır |
| Belgede cargo yazıyor, sonuçta yok | PASS | Hayır |
| Cevap iki poliçelik liste, yalnızca ilki alınıyor | PASS | Hayır |
| Tarihler ters | BLOCK | Evet |
| VIN biçimi bozuk (ör. 16 karakter) | BLOCK | Evet |
| Araçtaki VIN, coverage satırındakiyle uyuşmuyor veya eksik | BLOCK | Evet |
| Poliçe numarası yok, belge türü tanınıyor | BLOCK | Evet |
| Poliçe numarası yok, model belgeye "unknown" veya "quote" diyor | PASS | Hayır |
| Cevap yarıda kesilmiş | REVIEW | Kısmen: kod yalnızca "okunamadı" diyor, plan burada BLOCK istiyor |

VIN'de yalnızca biçime bakıyoruz. Kontrol hanesi hesabı yok, plan bunu 5b PR 3'e koymuş.

### Bu sonuçlar kaydedilebiliyor mu?

Evet. Uygulamanın geçici bir kopyasında, SQLite ve sentetik belgeyle kayıt adımına kadar denedim:

| Durum | Kütüphane | Uygulama | Kuyruktan kayıt |
|---|---|---|---|
| Tarihler yok | PASS | PASS | Kaydedildi, tarih boş |
| Tarihler yok, belge türü "unknown" | PASS | PASS | Kaydedildi, tarih boş |
| Model belgeye "quote" veya "application" diyor, alanlar dolu | PASS | PASS | Kaydedildi |
| Carrier adı yok | PASS | PASS | Kaydedildi |
| Coverage ve araç listeleri boş | PASS | PASS | Kaydedildi, 0 araç |
| Tanınmayan coverage satırı | **BLOCK** | **PASS** | Kaydedildi, o coverage uyarısız kayboldu |

**Neden önemli:** kuyruktan doğrudan kayıt yalnızca PASS alan işlere açık (`web/routes/process_policies.py:917`, `core/application/extraction_jobs.py:1211`). Yani PASS, inceleme ekranını açmadan kaydetmenin anahtarı.

**Sonrasında ne oluyor:** bitiş tarihi olmayan poliçe süresiz "active" görünüyor ve süresi dolacaklar listesine hiç girmiyor. COI doğrulaması ise tarihsiz poliçeyi reddediyor.

**Bilmediğimiz:** Gemini'nin bu hataları ne sıklıkla yaptığı ve üretimde tarihsiz kayıt olup olmadığı. Son canlı ölçümde kontroller temizdi. Bulgu "sık hata yapıyoruz" değil, "hata olursa yakalayacak kontrol eksik" demek.

İki açık daha var. Bunları koddan okuyarak doğruladım:
- **Doğrulama çağrısı başarısız olursa** durum yalnızca sonuca not ediliyor, kararı değiştirmiyor (`policyextract/pipeline/runner.py:869-922`).
- **Belgede geçen ama sonuçta olmayan coverage'ları** zaten tespit ediyoruz (`runner.py:427-434`), ama karar kuralları bu bilgiyi okumuyor.

## 3. Genel amaçlı SDK yapalım mı?

### Kodumuz ne kadar genel?

`policyextract` 114 Python dosyası, 18.118 satır. Satır sayıları ölçüm, sınıflandırma ise değerlendirme:

| Dosya bazında | Pay |
|---|---|
| Olduğu gibi genel | %9,5 |
| Parametre alırsa genel olur | %35,9 |
| Sigortaya özel | %54,6 |

### Uydurma fatura ürünüyle deneme

- **Kütüphaneye dokunmadan çalışmıyor.** Dışarıdan ürün kaydetmenin desteklenen bir yolu yok.
- **Yaklaşık 210 satırlık ürün paketi ve kütüphanenin 5 dosyasında +12/-2 satırla** fatura baştan sona geçti.
- **Yalnızca belgelenen 3 dosyalık etkinleştirme yapılırsa** faturanın kendi bölümü uyarı vermeden siliniyor ve sonuç yine PASS çıkabiliyor.
- **Satır sayısı yanıltıcı.** Prompt hâlâ "expert insurance underwriter" diyor, sonuçta boş araç ve sürücü alanları kalıyor. Yeni ürün eklemek mevcut ürünlerin cache kimliğini de değiştiriyor.

Deneme kayıtlı cevaplarla yapıldı. Tesisatın çalıştığını gösterir, çıkarma kalitesini göstermez.

### "Birçok LLM desteği" ne demek?

Zor olan bağlantı kodu değil:

- **Şema kontrolü bizde yok.** Şemaya uymayı tamamen Gemini'ye bırakıyoruz. Uymayan cevapların bir kısmını fark etmiyoruz, örneğin eksik bölüm PASS alabiliyor.
- **Şemamız her sağlayıcıya sığmıyor.** Commercial Auto'da 65 isteğe bağlı alan var, Claude'un katı modunda sınır 24. OpenAI kâğıt üstünde uygun.
- **Model adı sabit.** Cache anahtarında sağlayıcı bilgisi de yok. Aynı cache'i kullanan ikinci bir sağlayıcı, birincinin sonucunu alıyor.
- **Doğruluk taşınmıyor.** Her model için yeniden ölçüm gerekiyor.

### Talep ve rekabet

- **Bize en çok benzeyen açık kaynak projeler az kullanılıyor.** Aylık indirme: ExtractThinker yaklaşık 583, py-idp yaklaşık 75 (henüz üç aylık), ContextGem yaklaşık 8.000. İndirme sayıları otomatik sistemleri de içerir, zayıf bir göstergedir.
- **Kullanım dar araçlarda ve büyük projelerde.** Instructor ayda yaklaşık 10 milyon, Docling 4,6 milyon.
- **Sigortada da rakip var:** Sensible, Extend, Reducto, Fulcrum, FurtherAI, ayrıca acente yazılımı tarafında Vertafore ve Applied.

### Karar

| Adım | Ne zaman |
|---|---|
| A. Mevcut kütüphaneyi sağlamlaştırmak | Şimdi |
| B. Farklı bir sigorta ürünü eklemek, ürünün kendi bölümleri olması | İş gerektirince |
| C. Çekirdeği sigortadan ayırmak | Gerçek bir ikinci alan ve kullanıcı çıkınca |
| D. Dışarıya açmak | Şirketin yazılı izni ve en az iki dış ekip olunca |

`AGENTS.md` bugün genel belge platformunu ve yalnızca soyutlama için sağlayıcı eklemeyi yasaklıyor. Bulgular bu kuralları destekliyor. Kod şirketin olduğu için D adımında mülkiyet sorusu önce çözülmeli.

**Fikrimi ne değiştirir:** sigorta dışında gerçek bir kullanıcı, ya da kütüphanemizin düz model çağrısını aynı belgelerde açık farkla geçmesi.

## 4. Bu işi yapan araçlar

| Araç | Ne | Bizim için |
|---|---|---|
| LangExtract | Metinden çıkarma ve değerin metindeki yerini bulma | Fikir kaynağı, geçiş değil |
| Unstract | Uçtan uca belge platformu | Mimari dersler, geçiş değil |
| Instructor, Pydantic AI | Şemalı LLM çağrısı katmanı | İkinci sağlayıcı gerekirse Pydantic AI denenebilir |
| Docling | Belge okuma ve şemalı çıkarma | Bugün ihtiyaç yok |
| Extend, Sensible | Ücretli platformlar, sigorta şablonları var | Karşılaştırma testi için aday |
| AWS IDP Accelerator | Kural sonucuna göre incelemeye yollama | Bizim karar fikrine en yakın açık örneklerden |

**Düzeltme:** Daha önce PASS/REVIEW/BLOCK'u bizi ayıran şey olarak anlatmıştım. Parçaları Sensible, Extend, Google ve AWS'de de var. Birebir aynı paketi bulamadık, ama kopyalanabilir. Daha sağlam avantaj sigorta bilgisi ve gerçek poliçelerle ölçüm. Araştırmada hiçbir ürünü çalıştırmadık, özellikler belgelerine dayanıyor.

## 5. LangExtract

- Yalnızca metinle çalışıyor, PDF okumuyor. Resmi olarak desteklenen bir Google ürünü değil.
- Değerin metindeki yerini önce tam eşleşmeyle, bulamazsa yaklaşık eşleşmeyle arıyor.
- **Yaklaşık eşleşme bize uygun değil.** Koddan izlediğime göre 1.000.000 ararken 2.000.000'u, 2026 tarihi ararken 2025'i eşleşmiş sayabilir. Çalıştırarak denemedim.
- **Alınacak fikir:** her değerin belgede bulunup bulunmadığını ayrı bir durum olarak tutmak. Bizde poliçe numarası, VIN, tarih ve limitte yalnızca tam veya biçimi düzeltilmiş eşleşme sayılmalı.

## 6. Unstract'ın kaynak kodu

Lisansı AGPL-3.0. Kod senin isteğinle, öğrenmek için okundu. Bu raporda kod veya prompt metni yok, kararlar kendi cümlelerimizle anlatıldı. Hiçbir şey çalıştırılmadı.

### 6.1 Genel yapı

```text
API isteği → backend (Django) → dosya depoya → Postgres kuyruğu
  → orkestratör worker → dosya worker'ları → LLM executor
  → callback → durum, kullanım kaydı, bildirim
```

- Servisler: Django backend, React arayüz, birkaç küçük Flask servisi ve farklı rollerde çalışan tek bir worker imajı.
- Kuyruk mesajında dosyanın kendisi yok, hash'i var.
- API sonucu bir kez okunup siliniyor. Cevap yolda kaybolursa aynı adresten tekrar alınamıyor.

### 6.2 Kuyruğu Postgres'e taşımaları

RabbitMQ ve Celery yerine normal bir Postgres tablosu kullanıyorlar.

**İyi yapılanlar**
- Worker işi kısa süreli kiralıyor ve arka planda yeniliyor. Worker ölürse hızlı fark ediliyor, uzun işler de bölünmüyor.
- Para harcayan LLM işi hata verince kuyruk onu otomatik tekrarlamıyor. Aynı iş için iki kez ödeme riski azalıyor.
- "Kuyruğa verildi" bilgisi zaman damgasıyla tutuluyor. Bu kontrol, bir yük testinde kuyruğa hiç girmemiş 967 iş kaldığı için eklenmiş.
- Durdurulmuş ve çoğu tamamlanmış iş kilit altında korunuyor. Hata durumu ise geç gelen gerçek sonuçla düzeltilebiliyor.

**Bedeli**
- Yalnızca üç ana dosya yaklaşık 210 KB kod.
- İşin ortasında çökme olursa iş devam etmiyor, yaklaşık 2,5 saat sonra hata oluyor.
- Hatalı mesajlar için ayrı bir tablo yok.

**Bize uyar mı:** kuyruğun kendisi uymaz. Bizde belge başına bir ile üç çağrı var, dağıtılacak iş yok. Küçük kurallar ise değerli. Bizim Celery katmanının bunlardan hangilerine zaten sahip olduğunu kontrol etmedim.

### 6.3 Çıkarma motoru

- **Her alan ayrı bir soru.** Sorular sırayla soruluyor. Metin ve JSON alanı bir çağrı; sayı, tarih, e-posta ve evet/hayır alanı iki çağrı. 30 alan 30 ile 60 çağrı demek. Biz tek çağrıda hepsini alıyoruz.
- **Varsayılan olarak bütün metin her soruyla gönderiliyor.** Parçalara bölüp arama yapmak isteğe bağlı.
- **Şemayı sağlayıcıya zorlatmıyorlar.** JSON'u prompt ile isteyip metnin içinden ayıklıyorlar.
- **Eksik değer kayboluyor.** Sayı bulunamazsa ikinci çağrıda modelden 0 yazması isteniyor. Bozuk JSON boş nesneye dönüyor. Sonradan "belgede yok" ile "okuyamadık" ayrılamıyor.
- **Bu yolda (Prompt Studio) alan bazlı iş kuralı bulamadık.** Agent-KV'de kurallar var, 6.5'e bak.
- **Bazı özellikler sessizce çalışmıyor.** İkinci modelle kontrol ve değerlendirme ayarları açık görünse de eklenti yoksa atlanıyor. "Tek geçiş" seçeneği de normal döngüye dönüyor.

### 6.4 LLM sağlayıcı katmanı

14 sağlayıcı, LiteLLM üzerinden. "Birçok LLM desteği"nin gerçek maliyeti burada görünüyor:

- Ortak ayar dosyası 2.113 satır.
- Hangi modelin hangi ayarı kabul etmediği, elle tutulan model adı listeleriyle yönetiliyor.
- Tek bir LiteLLM hatası için iki fonksiyon kopyalanmış ve tam bir sürüme bağlanmış.
- Yalnızca hata mesajlarını okunur yapmak için yaklaşık 170 satır var.
- Fiyatı bilinmeyen model 0 dolar olarak kaydediliyor, yani "bedava" ile "bilinmiyor" aynı görünüyor.
- Cevabın neden durduğunu okuyorlar, ama token sınırında kesilen cevabı ayırmıyorlar.

**Ders:** maliyet ilk bağlantı değil, bitmeyen bakım ve zayıflayan garantiler.

**İyi fikir:** metin çağrılarında tekrar denemeyi tek katman yönetiyor, alt kütüphanelerin denemeleri kapalı. Görüntü yolu bunun dışında. İş yarıda kalsa da o ana kadarki başarılı çağrıların harcaması kaydediliyor, başarısız çağrının kendisi kaydedilmiyor.

### 6.5 Yeni tasarım: Agent-KV

Çağıran kişi belgeyi ve şemayı gönderiyor, her alan için kontrol durumu alıyor. Bize en yakın parça bu. **Ama çıkarma ve kontrol motoru kapalı kaynak.** Aşağıdaki ilk üç madde belgelerinden geliyor:

- **Kontrol yapılmadıysa "geçti" denmiyor.** Sonuç "kontrol edilmedi" oluyor. Eskiden varsayılan "geçti" imiş, sonra düzeltmişler. Bizim ikinci bölümdeki açıkla aynı konu.
- **Değerin belgede olup olmadığına bakılıyor.** Yoksa alan başarısız sayılıyor veya yeniden çıkarılıyor.
- **Kaybolan çıktı için ayrı neden kodları var.** "Belgede yok" ile "biz kaybettik" ayrılıyor.
- **Toplam kuralında bir satır okunamazsa** yarım toplamla karşılaştırmıyor, kuralı atlıyor. Bu doğru.
- **Ama atlanan kural sonuçta geçmiş gibi görünüyor.** Kendileri de bunu eksik olarak yazmış.

LLM'in yazdığı hesap kodunu çalıştıran bir sandbox da kurmuşlar. Statik kontrolü tek başına yaklaşık 1.380 satır ve kendi notlarına göre güvenlik garantisi değil. Bizde hesapları normal Python fonksiyonları yapıyor, buna ihtiyacımız yok.

### 6.6 Sürümleme ve test

- **Taslak ile yayınlanan ayrı,** iyi fikir. Ama yeni yayın eskisinin üstüne yazıyor. Geri dönüş yok ve incelenen kayıtlarda bir sonucun hangi prompt sürümünden çıktığı görünmüyor.
- **Dosya cache'i yalnızca dosya içeriğine bakıyor.** Prompt değişse de eski sonuç dönebilir. API'de bu cache varsayılan olarak kapalı.
- **Yayınlamadan önce her sorunun çalıştırılmış olması gerekiyor,** ama sonucun doğru olması gerekmiyor. Zorla yayınlama bu kontrolü atlıyor.
- **Test düzeni güçlü.** Kritik akışlar bir listede ve çoğu, geçen bir teste bağlı. Bilinen boşluklar yalnızca uyarı veriyor. Testler de bağlantıyı kanıtlıyor. Depoda doğruluk ölçümü bulamadık.

### 6.7 Nerede biz daha iyiyiz?

| Konu | Biz | Unstract (açık sürüm) |
|---|---|---|
| Çağrı sayısı | 1 çıkarma; gerekirse 1 sınıflandırma ve 1 doğrulama | Alan başına 1-2 |
| Çıktı şeması | Sağlayıcı zorluyor | Prompt ve metin ayıklama |
| Eksik değer | Boş kalıyor | 0 veya boş nesne olabiliyor |
| İş kuralları | Var, neden koduyla | Prompt Studio'da bulunamadı; Agent-KV'de yalnızca uyarı veren kurallar var |
| Cache | Prompt ve şema değişince yenileniyor (Gemini sistem talimatı hariç) | Yalnızca dosya içeriği |
| Doğruluk ölçümü | Var, küçük | Bulunamadı |

Bu, onların doğruluğunun düşük olduğu anlamına gelmez. Doğruluklarını ölçmedik.

## 7. Extend

- **`doc1-templates`:** yaklaşık 50 hazır şablon, MIT lisanslı. Şema ve iş akışı var, motor yok. Auto dec page şablonunda cargo, NTL ve APD yok, limitler düz yazı. Bizim şemamız bu alanda daha ayrıntılı.
- **COI şablonu:** sigortacılar, NAIC, poliçeler, ek sigortalı, subrogation ve certificate holder var. Any/owned/hired kutuları ve CSL/split ayrımı yok. "Incoming COI Requests" işi için başlangıç listesi olabilir.
- **`extend-python-sdk`:** çoğunlukla otomatik üretilmiş API istemcisi.
- **Alınacak fikirler:** değerlendirmede alan bazında beklenen/bulunan/doğru sayıları, ve PDF doldururken eşleşmeyen alanların raporu. İkincisi bizim COI formlarına uyar.

## 8. Doğruluk ve maliyet: bugün ne diyebiliriz?

- **Maliyet iyi:** 7 Aralık ölçümünde 10 örnek (9 farklı belge) iki kod sürümünde birer kez çalıştı. 20 çalıştırma toplam 0,0657 dolar, çalıştırma başına yaklaşık 0,3 sent.
- **"%100 doğru" diyemeyiz.** Bundan sonraki ayrı bir ölçümde 257/257 kontrol doğru çıktı, ama yalnızca 10 örnekte (9 farklı belge) ve kuralları düzeltirken kullandığımız belgelerde.
- **Eski çıktılar uyarıyor:** Eylül'den kalan 105 çıktıda 17 yanlış değer vardı: 13 muafiyet, 2 sigortalı adı, 2 limit. PASS alan 81 çıktının 12'sinde en az bir yanlış vardı, 26'sında beklenen en az bir coverage yoktu. Aynı 17 belgenin tekrarları ve eski kod olduğu için bugünkü doğruluk sayılmaz.
- **Grounding bunların hiçbirini yakalamazdı.** 15'i belgede başka yerde yazıyordu, 2'si taranmış belgedeydi. Bu yüzden grounding'i planda öne değil, sonraya koydum.
- **Kapsam dar:** 16 örnekten 6'sı 10 sayfa sınırına takıldı.
- **Maliyet bazı durumlarda eksik görünebilir.** Düşünme token'larını çıktıya eklemiyoruz (`policyextract/providers/gemini.py:280-289`). Fiyatı tanımlı olmayan model de sessizce varsayılan fiyatla hesaplanıyor (`modules/extraction/host_hooks.py:163-165`). Bugünkü modelin fiyatı tanımlı. Gerçek farkı faturayla karşılaştırmadım.

## 9. Uygulama planı

Henüz hiçbir şey uygulanmadı. Her iş ayrı, tek başına birleştirilebilen bir PR olarak düşünüldü. Satır sayıları testler dahil kaba tahmindir.

### 9.1 Özet

| # | İş | Boyut | Kararı değiştirir mi? | Mevcut planda var mı? |
|---|---|---|---|---|
| 1 | BLOCK, PASS'a dönmesin | ~200 satır | Evet | Hayır |
| 2 | REVIEW nedenini göster, kayıttaki 500 hatasını kaldır | ~300 | Hayır | Hayır |
| 3 | Zorunlu alanlar ve belge türü | ~300 | Evet | Hayır |
| 4 | Cevabın neden durduğunu oku | ~400 | Evet | Kısmen, 5b PR 5 |
| 5 | Dürüst maliyet kaydı | ~300 | Hayır | Yalnızca tekrar deneme kısmı, 5b PR 5 |
| 6 | PASS alıp yanlış çıkanları ölç | ~200 | Hayır, rapor | Kısmen, M5 |
| 7 | Çalıştırma kimliği ve deneme kaydı | ~600 | Hayır | Kısmen, 3d |
| 8 | Yeni Gemini modeli | ~200 ve canlı ölçüm | Model değişir | Hayır |
| 9 | Eksik bölüm, boş liste ve bozuk satır | ~600 | Önce kayıt; bozuk satır hemen | Kısmen, 5b PR 5 |
| 10 | Yarım kalan doğrulama | ~200 | Evet | Kısmen, 5b PR 1 |
| 11 | Değeri belge metninde ara | ~600 | Önce kayıt | Evet, 5b PR 4 |
| 12 | VIN kontrol hanesi | ~150 | Hayır, kayıt | Evet, 5b PR 3 |
| 13 | Ayarlanabilir model | ~400 | Hayır | Hayır; şimdilik ertele |

**Sıra:** 1 ve 2 birlikte → 3 → 4 → 5 → 6 → 7 → 8 → 9 ve 10 → 11 ve 12 → kıyaslama testi (10. bölüm).

Model değişikliği 11'den önce geliyor, çünkü yanlış alarm ölçümünü eski modelle yapmak ölçümü geçersiz kılar.

### 9.2 Ortak kurallar

- **Yeni uyarılar REVIEW verir, BLOCK değil.** Personel kontrol edip kaydedebilir, yalnızca hızlı kayıt kapanır. Sigortalı adı eksikse veya tarih okunamıyorsa önce alanı düzeltmesi gerekir. Tek BLOCK istisnası 4. iş.
- **Yanlış alarm verebilecek kural önce yalnızca kaydedilir.** Sonuç `extraction_runs.quality_flags_json` içine yazılır, karar değişmez. Veritabanı değişikliği gerekmez.
- **Kuralı açma koşulu:** her ürün için ayrı ayrı, en az 59 farklı belgede sıfır yanlış alarm. Bu, gerçek oranın %95 güvenle %5'in altında olduğunu gösterir. Bir yanlış alarm çıkarsa 93 belge gerekir.
- **Bakılamayan belge yanlış alarm sayılır.** Yüklenen PDF 24 saatte siliniyor. Bakılmayanları dışarıda bırakmak sonucu olduğundan iyi gösterir.
- **Her kayıt döneminin bir karar tarihi olur.** Yoksa kurallar sonsuza kadar "deneme"de kalır. Personal Auto 59 belgeye hiç ulaşamayabilir, o zaman o tarihte sen karar verirsin.
- **Web ve worker birlikte yayınlanır.** Eski süreç yeni neden kodunu tanımaz.
- **Donmuş testler bilerek güncellenir,** gerekçesi PR'a yazılır. Sonucu değiştiren her PR ürünün `VERSION` değerini artırır. Cache yenilenirse tekrar yüklenen belge yeniden ücretlenir.
- **Geri alma:** deneme kuralı yalnızca kayda döner, diğerlerinde commit geri alınır. Kod kaydı silinmez, yoksa eski işler okunamaz.

### 9.3 Aşama 1: kapıyı kapat

**1. BLOCK, PASS'a dönmesin**
- **Sorun:** uygulama kararı sadeleştirilmiş veriden yeniden hesaplıyor. Reddedilen satırın kaydı orada olmadığı için BLOCK kayboluyor (`core/application/extraction_jobs.py:1764-1779`).
- **Değişecek:** personel sorunu gidermediyse ilk neden kodları korunur ve karar REVIEW olur. Temizleme koda göre değil, alanın yerine göre yapılır.
- **Aynı kural REVIEW için de gerekli.** Bugün personel eksik tarihi doldursa bile eski uyarı kalıyor.
- **Ek:** inceleme sayfası reddedilen coverage satırını gösterir.
- **Test:** üç ret türü kuyruktan kaydedilemez. Düzeltilmiş VIN ve doldurulmuş tarih engel olmaz.

**2. Nedeni göster, 500 hatasını kaldır**
- **Sorun:** kuyruk ve inceleme sayfası REVIEW nedenini göstermiyor. Ayrıca sigortalı adı yoksa, ya da belge türü "unknown" iken poliçe numarası yoksa, satır "Ready to save" diyor ama kaydedince 500 hatası çıkıyor.
- **Değişecek:** her kod için "Bitiş tarihi eksik" gibi bir açıklama ve alan bazında form hatası.
- **Test:** etiketsiz kod kalmaz, kuyruk satırında belge değeri görünmez, hatalı kayıt veritabanına yazmaz.
- **Neden 1 ile birlikte:** nedeni görünmeyen REVIEW yalnızca fazladan tıklama demek.

**3. Zorunlu alanlar ve belge türü (Commercial Auto)**
- **Sorun:** yalnızca poliçe numarası aranıyor. Personal Auto tarihleri zaten kontrol ediyor.
- **Değişecek:** başlangıç tarihi, bitiş tarihi veya sigortalı adı yoksa REVIEW. Zeyilnamede yalnızca başlangıç tarihi aranır.
- **Belge türü kuralı atlatmamalı.** Model belgeye "unknown", "application" veya "quote" derse bugünkü zorunlu alan kontrolü hiç çalışmıyor (`policyextract/validation/rules.py:69-77, 289-291`). Tam poliçe istendiyse kural her durumda uygulanmalı.
- **Belge türü belirsizse REVIEW.** Model tam poliçe beklerken bu üç türden birini söylüyorsa alanlar dolu olsa bile insan bakmalı. Eski 105 çıktıda 6 "quote" ve 6 "application" cevabı vardı; bunların 8'i PASS alıyor. Yani bu kural ek inceleme getirir.
- **Okunamayan tarih** ayrı bir uyarı koduyla REVIEW olur. `03/15/26` gibi iki haneli yıl geçerli sayılır, çünkü uygulama onu zaten kabul ediyor. Ters tarih BLOCK kalır.
- **Zorunlu alanların beklenen etkisi:** eldeki 98 eski sonuçta ve 17 belgede eksik tarih veya isim yok, yani bu örnekte ek iş çıkarmıyor.
- **Dosyalar:** `products/commercial_auto/validators.py`, `validation/rules.py`.

**4. Cevabın neden durduğunu oku**
- **Sorun:** Gemini "token sınırında kestim" dese bile JSON düzgünse PASS alıyor. Ret, kesilme ve bozuk cevap aynı görünüyor.
- **Değişecek:** kesilen (`OUTPUT_TRUNCATED`) ve reddedilen (`PROVIDER_REFUSED`) cevap veri döndürmez, uygulamada açık mesajlı başarısız iş olur. Nedeni belirsiz ama okunabilir cevap REVIEW alır.
- **Temel parça:** cevapla ilgili bulgular sonuçla birlikte saklanır. Bugün cache'ten dönen sonuçta bu bilgi kayboluyor. 9 ve 10 da bunu kullanır.
- **Test:** her neden, boş cevap, gelecekte eklenecek bir neden, sınıflandırma ve doğrulama çağrıları.
- **Dosyalar:** `providers/base.py`, `providers/gemini.py`, `pipeline/runner.py`, `api.py`, `testing/replay_provider.py`, `modules/extraction/entry.py`.

**5. Dürüst maliyet kaydı**
- **Sorun:** düşünme token'ları ücretsiz sayılıyor, kullanım bilgisi gelmeyen çağrının kaydı siliniyor, fiyatı bilinmeyen model sessizce varsayılan fiyatı alıyor.
- **Değişecek:** düşünme token'ları çıktı fiyatıyla eklenir. Bilgisi gelmeyen çağrı rezerve edilen tutarla kaydedilir. Maliyet "biliniyor, tahmini, bilinmiyor" diye ayrılır.
- **Dikkat:** bugünkü kod başarılı olmayan her kaydı 0 dolar sayıyor (`core/application/usage_service.py:78-87`) ve hata listesine koyuyor (`core/application/telemetry_queries.py:366`). İkisi de düzeltilmeli.
- **Ek:** SDK'nın kendi tekrar denemesi açıkça kapatılır. Bugün zaten kapalı, ama yalnızca varsayılan ayar sayesinde.

### 9.4 Aşama 2: ölç ve modeli değiştir

**6. PASS alıp yanlış çıkanları ölç**
- **Bugün:** bu sayı raporda var, ama sürümü durdurmuyor. VIN değerleri de karşılaştırılmıyor, yalnızca araç sayısına bakılıyor.
- **Değişecek:** VIN karşılaştırması eklenir. Hatalar iki grupta gösterilir: kimlik ve tarihler, tutar ve coverage'lar.
- **Kapı:** önce yalnızca rapor. Yeterli belge toplanınca "öncekinden kötü olamaz" kuralına dönüşür.

**7. Çalıştırma kimliği ve deneme kaydı**
- **Kimlik:** her çalıştırmaya ürün sürümü, cache sürümü, sağlayıcı ve gerçekten cevap veren model yazılır. Başarısız çalıştırmalar dahil.
- **Cache açığı:** sistem talimatı, sıcaklık, çıktı sınırı ve `extraction_postprocess.py` bugün cache kimliğinde değil. Bunlar değişirse eski sonuç dönebilir.
- **Yarıda kalan iş:** worker çöküp iş tekrar çalışınca ikinci deneme bugün kayıt alamıyor. Deneme numarasıyla almalı.
- **Deneme listesi ürün bazında tutulur.** Tek liste olursa Personal Auto'nun bugün çalışan kuralları yanlışlıkla kapanabilir.
- **Neden tek sürümde:** kimlik ve deneme kaydı için 47 donmuş test iki kez değil bir kez güncellenir. Sürüm veya model değişince parmak izleri yine güncellenir.

**8. Yeni Gemini modeli**
- **Son tarih:** `gemini-3.1-flash-lite` için en erken kapanış 7 Mayıs 2027. Google'ın önerdiği yeni model `gemini-3.5-flash-lite`.
- **Ölçüm:** aynı kodun iki kopyası, yalnızca model farklı. Önce tek belgeyle uyum, sonra eldeki 10 örnekte (9 farklı belge) üçer tur.
- **Sınırı:** bu belgeler kuralları ayarlarken kullanıldı. Ölçüm kötüleşmeyi gösterebilir, yeni modelin iyi olduğunu kanıtlamaz. Bu yüzden mümkünse geçmeden önce en az 30 görülmemiş belge de ölçülmeli.
- **Bütçe:** beklenen yaklaşık 0,26 dolar, istenecek tavan 1 dolar.
- **Geçiş koşulu:** belge belge bakınca yeni model eskisinden kötü değil, kesilen veya reddedilen cevap yok. "Sıfır hata" şartı koymuyorum, bugünkü model de onu geçemeyebilir ve süre biter.
- **Maliyet:** çalıştırma başına yaklaşık 0,33 sentten 0,39-0,55 sente. Fiyat tablomuz 16 Aralık 2026'da Google'ın listesiyle aynıydı. Token sayısının aynı kalacağı ise varsayım.
- **Dikkat:** çağrı başına ayrılan 0,05 dolar en uzun cevaba yetmez, artırılmalı.
- **Geri alma:** yalnızca eski model açık kaldığı sürece mümkün.

### 9.5 Aşama 3: kanıt topla, sonra aç

**9. Eksik bölüm ve bozuk satır**
- **Şema kontrolü:** 30-60 satırlık kendi kontrolümüz yeter, yeni paket gerekmez. Eksik bölüm ve atılan ikinci poliçe önce kaydedilir, koşul sağlanınca REVIEW olur.
- **Eksik içerik:** carrier adının olmaması ve coverage listesinin boş gelmesi de aynı şekilde önce kaydedilir, sonra REVIEW olur.
- **Bozuk satır:** coverage veya araç listesindeki tek bir bozuk satır bugün bütün işi düşürüyor. Sonra kısmi sonuç REVIEW ile gelir. Sürücü satırları da kapsanır, çünkü orada bozuk satır PASS alıyor.

**10. Yarım kalan doğrulama**
- **Sorun:** doğrulama çağrısı başarısız olursa, sonuç çözülmezse veya 12 hedef sınırı aşılırsa PASS kalabiliyor.
- **Değişecek:** `VERIFICATION_INCOMPLETE` ile REVIEW. Doğrulaması olmayan Personal Auto etkilenmez.
- **Doğrudan açılabilir,** çünkü tahmin değil, kontrol gerçekten bitmemiştir. Eldeki 68 PASS sonucun 3'ünü etkiliyor.

**11. Değeri belge metninde ara (grounding)**
- **Kapsam:** poliçe numarası, VIN, iki tarih, sigortalı adı. Sonuç: bulundu, bulunamadı, bakılamadı.
- **Ölçüm:** metinli 15 belgede doğru değerlerin hiçbiri kaçmadı. 15 belge az olduğundan bu yalnızca "yanlış alarm oranı %18'in altında" demek.
- **Biçim önemli:** düz aramada 16 başlangıç tarihinden yalnızca 3'ü bulundu, tarih biçimleri çevrilince hepsi. Katı kelime sınırı 2 belgede VIN'i kaçırdı.
- **Ne yakalar:** uydurma veya yanlış okunmuş numara. Tek hanesi değişmiş poliçe numarası ve VIN metinde hiç çıkmadı.
- **Ne yakalamaz:** yanlış alana yazılmış gerçek bir değer. Ayrıntı 9.6'da.
- **Hariç:** NAIC, çünkü bazen kendi tablomuzdan geliyor. Limit ve muafiyet yalnızca kaydedilir.
- **Mevcut plandan fark:** plan NAIC ve limitleri de kritik sayıyor ve `require_grounding` ayarını öngörüyor. Ayrıca metni olmayan sayfanın "geçti" sayılmamasını istiyor. Tam taranmış belgeyi hemen REVIEW yapmak yerine önce oranını ölçmeyi öneriyorum.

**12. VIN kontrol hanesi**
- **Ölçüm:** rastgele tek karakter hatalarının %92,7'sini yakalıyor.
- **Ama** doğru 23 VIN'den biri belgede öyle basıldığı halde hesabı tutmuyor. Bu yüzden asla BLOCK olmamalı.
- **Öneri:** şimdilik yalnızca kayıt. Metinli belgede 11. iş daha kesin.
- **Mevcut plandan fark:** plan bu hesabı Kuzey Amerika VIN'lerinde zorunlu tutuyor ve 17 tane 1'den oluşan sahte VIN'i BLOCK yapıyor. O VIN hesabı geçiyor ve bugün PASS alıyor, bu yüzden ayrı bir kural ister.

**13. Ayarlanabilir model (ertele)**
- Model değiştirmek için şart değil, sabitleri değiştirmek cache açısından zaten güvenli. İkinci bir proje gerekirse veya model ölçümü sıklaşırsa yapılır.

### 9.6 Bu plan neyi çözmez?

Hepsi bittiğinde bile şunlar PASS alabilir:

- **Yanlış limit veya muafiyet.** Yanlış tutar çoğu zaman belgenin başka yerinde de yazıyor. Denenen 37 limitin 9'unda (%24) limitin iki katı da belgede yazıyordu.
- **Eksik coverage.** Mevcut metin uyarımız çok gürültülü: doğru ve tam sonuçta bile 15 belgenin 12'sinde alarm veriyor.
- **Yanlış alana yazılmış gerçek değer,** örneğin sigortalı yerine carrier adı.
- **Taranmış belgede uydurma numara.**
- **Araç listesi boş, VIN hiç yok veya süre olağandışı** (ör. 10 yıllık poliçe). Bunlar için henüz kural önermiyorum, önce ne sıklıkla olduğunu bilmeliyiz.
- **Deneme aşamasındaki her şey,** kural açılana kadar.

Tutarlar için sonraki deney: tutarı coverage adının yakınında aramak. Bunun işe yarayıp yaramadığını ölçmedik.

## 10. Kıyaslama testi: kütüphanemiz ne katıyor?

- **Belgeler:** kütüphaneyi geliştirirken kullanılmamış 30-50 poliçe. Seçerek değil, geliş sırasıyla. En az 6 sigortacı, en az 5 taranmış belge.
- **Karşılaştırma:** (A) tek Gemini çağrısı, aynı model, kısa prompt ve üç basit kural. (B) bizim kütüphane. Üçer tur.
- **Adil olması için:** A'nın prompt'u belgeler görülmeden dondurulur. Doğru cevaplar model çıktısına bakılmadan PDF'ten yazılır ve ikinci kişi kontrol eder.
- **Bakılacaklar:** PASS alıp yanlış olan belge, doğru PASS oranı, REVIEW oranı, alan hataları, eksik coverage, maliyet, süre.
- **Maliyet:** 50 belgede yeni modelle yaklaşık 1,2-1,7 dolar, tavan 3 dolar.
- **Eşik baştan yazılır:** iki taraf en az 6 belgede farklı sonuç vermeli ve hepsi aynı taraf lehine olmalı. Doğru PASS oranı en çok 10 puan düşebilir. Karışık sonuçta işaret testi kullanılır (p < 0,05).
- **Gizlilik:** belgeler özel klasörde kalır, rapora yalnızca sayılar girer. Sensible veya Extend bu teste dahil değil.

| Sonuç | Anlamı |
|---|---|
| Kütüphane belirgin daha iyi | Karmaşıklık karşılığını veriyor |
| Belirgin fark yok | Eşit oldukları kanıtlanmaz, ama sonucu hiç düzeltmeyen adımlar sadeleştirilebilir |
| Düz çağrı daha iyi | Yeni ürün eklemeyi durdur, kütüphaneyi sadeleştir |
| İkisinde de çok hata | Sorun model, prompt veya kontrollerde |

50 belgede sıfır hata bile gerçek oranın yalnızca yaklaşık %6'nın altında olduğunu gösterir.

## 11. Senin vereceğin kararlar

| Karar | Önerim |
|---|---|
| Aşama 1'e başlayalım mı? | Evet |
| Tarihsiz Commercial Auto REVIEW mı, BLOCK mu? | REVIEW |
| Modelin "quote", "application" veya "unknown" dediği belge hızlı kaydedilsin mi? | Hayır, REVIEW olsun |
| Kesilen cevap nasıl görünsün? | Açık mesajlı başarısız iş |
| REVIEW kaydında onay kutusu olsun mu? | Önce nedenleri gösterelim, sonra bakalım |
| Tam taranmış belge PASS alabilsin mi? | Şimdilik evet, oranını ölç |
| Zeyilname hızlı kaydedilsin mi? | Hayır. Bugün yanlışlıkla "Needs correction" görünüyor, bu ayrı bir iş |
| Üretimde salt okunur sayım: boş tarihli poliçe, BLOCK'tan kaydedilen iş, token farkı | Onayla |
| Yeni model ölçümü, en çok 1 dolar | Onayla |
| Yeni modele geçmeden en az 30 görülmemiş belge mi ölçelim, riski mi kabul edelim? | Belge bulunursa ölçelim |
| Kıyaslama belgeleri ve en çok 3 dolar | Test Aşama 3'ten sonra; belge toplamaya şimdiden başlanabilir |
| Plandaki "copyleft kod okunmaz" kuralı | Plana bu incelemeyi not et, uygulamada yalnızca bu raporu kullan |
| SDK'dan beklentin: şirket içi kullanım, itibar, gelir? | Cevap 3. bölümdeki kararı değiştirebilir |

Her merge ve GitLab'a her gönderim ayrıca onay ister.

## 12. Yapmayalım

- Postgres kuyruğunu veya alan başına soru yöntemini almak
- Bozuk JSON'u otomatik onarmak: yarım cevabı tam gösterir
- İki model anlaşamazsa değeri silmek: REVIEW ve neden kodu daha iyi
- Alan başına tekrar tekrar çıkarma: tek doğrulama kuralımıza aykırı
- Metindeki coverage uyarısını karara bağlamak: bugünkü haliyle çok gürültülü
- Boş tarihli eski kayıtlara tarih uydurmak: önce sayılır, sonra belgeden düzeltilir
- LiteLLM eklemek: PyPI'da 2026 Mart'ta iki, Ekim'de bir sürümü (1.107.0) ele geçirilmişti
- Beş sağlayıcı bağlantısı yazmak: gerekirse bir tane

## 13. Ne kadar güvenilir?

**Kendim çalıştırarak doğruladım:** 2. bölümdeki kararlar ve kayıt denemeleri. Unstract'ın beş ana iddiasını ve 8. bölümdeki maliyet bulgularını da kaynak koddan okudum.

**Ayrı kontrollerden geçti:** SDK, pazar ve Unstract iddialarının çoğu. Plan ve son metin de hatalarını bulmaya çalışan iki ayrı kontrolden geçti, çıkan düzeltmeler işlendi.

**Zayıf kalanlar:**
- **Örnek küçük:** 17 farklı belge, çoğu Commercial Auto. Zeyilname ve teklif yok. Oranlar üretime genellenemez.
- **Hata sıklığı bilinmiyor:** Gemini'nin gerçek belgelerde ne sıklıkla eksik veya uydurma cevap verdiğini ölçmedik.
- **Denemeler SQLite'ta yapıldı,** PostgreSQL'de değil. Üretim verisine bakılmadı. COI'nin tarihsiz poliçeyi reddettiği yalnızca doğrulama adımında denendi, COI ekranı çalıştırılmadı.
- **Agent-KV'nin kalite kontrolü** yalnızca belgelerinden biliniyor.
- **"Bulunamadı" ifadeleri** sınırlı aramaya dayanıyor. Rakiplerin fiyat ve doğruluk iddiaları kendi beyanları.
- **LangExtract bölümü ve Extend SDK notları** son kontrole girmedi.
- **Pazar talebi** kullanıcılarla konuşarak ölçülmedi.

## Kaynaklar

- Unstract: https://github.com/Zipstack/unstract/tree/16fcc79b546007de79f7ce136336117acd06ffde
- LangExtract: https://github.com/google/langextract
- Extend: https://github.com/extend-hq/doc1-templates, https://github.com/extend-hq/extend-python-sdk, https://www.extend.ai/templates/certificate-of-liability-insurance
- Gemini kapanış tarihleri: https://aistudio.google.com/docs/deprecations
- Claude şema sınırları: https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- AWS IDP Accelerator: https://aws-solutions-library-samples.github.io/accelerated-intelligent-document-processing-on-aws/rule-validation/
- Sensible doğrulama kuralları: https://docs.sensible.so/docs/validate-extractions.md
- LiteLLM olayları: https://infoq.com/news/2026/03/litellm-supply-chain-attack/, https://mend.io/blog/litellm-1-107-0-compromised
- Kendi planımız: `docs/execplans/extraction_library.md`, önceki araştırma: `docs/execplans/extraction_library_survey_2026-11.md`
