# Yarış mühendisi agent

## Parçalar

| Parça | Dosya | İş |
|---|---|---|
| Tool'lar | `f1tp/agent/tools.py` | 14 fonksiyon: durum, lastik, pit, undercut, tur karşılaştırma, ekran açma, karar kaydı |
| Hesaplar | `f1tp/strategy.py` | Tool'ların kullandığı test edilmiş matematik |
| Alarm | `f1tp/agent/watch.py` | Ne zaman konuşmaya değer? Kural tabanlı, model yok |
| Talimat ve bağlam | `f1tp/agent/brief.py` | Rol metni; tool'suz sohbet için hazır veri paketi |
| Karar kaydı | `f1tp/agent/calls.py` | Cevabın biçimini doğrular, tahminleri sonradan puanlar |
| Bağlantı | `f1tp/agent/mcp_server.py` | Tool'ları MCP üzerinden Claude'a açar (`wait_for_alert` burada) |
| Evaluation | `f1tp/agent/evaluate.py` | Geleceği görmeyen sorular, cevap anahtarı, puan |

**Kural:** sayıyı kod üretir, kararı model verir. Replay'i ilerleten bir tool bilerek yok: agent geleceğe atlayıp cevaba bakamasın.

**Kör olmayan tahmin:** replay'i geri sarmak modele gördüğünü unutturmaz. MCP sunucusu konuşmanın gördüğü en ileri anı tutar; daha erken bir anda verilen karar "not blind" işaretlenir ve puana girmez. Yeni oturum açıp baştan başlamak en temizi.

## API'siz iki kullanım yolu

**1. Claude Code (gerçek agent döngüsü).** Proje kökünde `.mcp.json`:

```json
{"mcpServers": {"pitwall": {"command": ".venv/bin/python", "args": ["-m", "f1tp.agent.mcp_server"]}}}
```

`make live` çalışırken bu klasörde yeni bir oturum aç, `pitwall` sunucusunu onayla ve sor: "Leclerc'in yarış mühendisi ol, yarışı izle." API key istemez, Claude aboneliğinin kullanım limitinden harcar.

**2. Kopyala-yapıştır (herhangi bir sohbet).** Engineer ekranında soruyu seç, "Copy prompt with race data", sohbete yapıştır, JSON cevabı geri yapıştır. Model burada tool seçmez, veriyi hazır alır. Yani muhakemeyi sınar, agent döngüsünü sınamaz.

## Evaluation

```bash
make eval-prompts
```

5 noktada (tur 12, 20, 28, 36, 44) 10'ar soru yazar: 15 sayı, 35 olasılık. Her `data/eval/lap_NN.prompt.md` dosyasını **ayrı ve yeni** bir sohbete yapıştır, cevabı `lap_NN.answer.json` olarak kaydet.

```bash
make eval-grade
```

- **Sayılar:** tool sonucunu doğru okudu mu?
- **Olasılıklar:** Brier skoru (0 mükemmel, düşük iyi). Karşılaştırma: hep %50 diyen 0.250, "hiçbir şey değişmez" diyen 0.280.

Sürücü adları kodla değiştirilir, çünkü model yarışın sonucunu eğitim verisinden hatırlayabilir. **Sınırlar:** tek yarış; tur sayısı ve süreler pisti yine de ele verebilir; 35 tahmin birbirinden bağımsız değil. Küçük farklardan sonuç çıkarma.
