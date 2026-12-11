"""Interfejs planu lekcji (jeden plik HTML, po polsku, bez zewnetrznych zasobow: CSP/RODO)."""

UI_HTML = """<!doctype html>
<html lang="pl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Plan lekcji ZSEL</title>
<style>
body{font-family:Arial,Helvetica,sans-serif;margin:0;color:#161616;background:#f6f8fb}
header{background:#2C5DA0;color:#fff;padding:14px 20px}header h1{margin:0;font-size:20px}
main{max-width:1100px;margin:16px auto;padding:0 16px}
.card{background:#fff;border-radius:8px;padding:14px;margin-bottom:14px;box-shadow:0 1px 3px #0002}
select,button{font-size:15px;padding:6px 10px;margin-right:6px}
button{background:#2C5DA0;color:#fff;border:0;border-radius:4px;cursor:pointer}
table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccd;padding:6px;font-size:13px;vertical-align:top}
th{background:#e8eef7}.msg{color:#D4293D}.small{color:#555;font-size:12px}
</style></head><body>
<header><h1>Plan lekcji — Zespół Szkół Elektrycznych w Opolu</h1></header>
<main>
<div class="card" id="kto">Ładowanie…</div>
<div class="card">
 <label>Widok: <select id="tryb"><option value="klasa">klasa</option><option value="nauczyciel">nauczyciel (pseudonim)</option></select></label>
 <select id="wybor"></select><button id="pokaz">Pokaż plan</button>
 <a id="ical" href="#" class="small">Pobierz iCal (kalendarz)</a>
 <div class="msg" id="blad"></div>
</div>
<div class="card"><div id="plan">Wybierz klasę lub nauczyciela.</div></div>
<div class="card small">Plan startowy jest wersją roboczą opartą na ramowych godzinach; nauczyciele występują pod pseudonimami.
Dyrekcja i administrator mogą wgrać plan docelowy.</div>
</main>
<script>
const $=id=>document.getElementById(id);
const PRZ={pol:'Język polski',ang:'Język angielski',niem:'Język niemiecki',mat:'Matematyka',fiz:'Fizyka',chem:'Chemia',biol:'Biologia',geo:'Geografia',hist:'Historia',wos:'WOS',wf:'Wychowanie fizyczne',rel:'Religia',edb:'Edukacja dla bezpieczeństwa',biz:'Biznes i zarządzanie',inf:'Informatyka',dor:'Doradztwo zawodowe',ezdr:'Edukacja zdrowotna',zaw_el:'Elektrotechnika (zaw.)',zaw_masz:'Maszyny elektryczne (zaw.)',zaw_elektron:'Elektronika (zaw.)',zaw_inf:'Informatyka zawodowa',zaw_tele:'Teleinformatyka (zaw.)',zaw_mech:'Mechatronika (zaw.)',zaw_auto:'Automatyka (zaw.)'};
const nz=x=>PRZ[x]||x;
async function api(p){const r=await fetch(p,{credentials:'same-origin'});
 if(!r.ok){let d='';try{d=(await r.json()).detail}catch(e){} throw new Error(r.status+': '+(d||r.statusText))}
 return r.json()}
async function lista(){const t=$('tryb').value;const l=await api('/api/plan/'+(t=='klasa'?'klasy':'nauczyciele'));
 $('wybor').innerHTML=l.map(x=>'<option>'+x+'</option>').join('')}
async function pokaz(){$('blad').textContent='';try{
 const t=$('tryb').value,w=$('wybor').value;const d=await api('/api/plan/'+t+'/'+encodeURIComponent(w));
 const dni=['pon','wt','sr','czw','pt'],nazwy=['Pon','Wt','Śr','Czw','Pt'];let h='<table><tr><th>Lekcja</th>'+nazwy.map(n=>'<th>'+n+'</th>').join('')+'</tr>';
 for(let p=1;p<=9;p++){h+='<tr><th>'+p+'</th>';for(const dz of dni){const c=d.find(x=>x.dzien==dz&&x.okres==p);
  h+='<td>'+(c?nz(c.przedmiot)+'<br><span class="small">'+(t=='klasa'?c.nauczyciel:c.klasa)+' · sala '+c.sala+'</span>':'')+'</td>'}h+='</tr>'}
 $('plan').innerHTML=h+'</table>';$('ical').href='/api/plan/ical/'+t+'/'+encodeURIComponent(w)}catch(e){$('blad').textContent=e.message}}
$('tryb').onchange=()=>lista().catch(e=>$('blad').textContent=e.message);$('pokaz').onclick=pokaz;
api('/api/plan/me').then(m=>{$('kto').textContent='Zalogowano: '+m.uzytkownik+' — rola: '+m.rola+(m.plan_zaladowany?'':' (brak załadowanego planu)');return lista()})
 .catch(e=>{$('kto').innerHTML='<span class="msg">'+e.message+'</span>'});
</script></body></html>
"""
