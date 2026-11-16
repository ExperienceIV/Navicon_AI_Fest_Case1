#!/usr/bin/env python3
"""Create an offline, vector PDF handout based on the Navicon AI Fest slide deck.
This is a reproducible presentation export, not a byte-identical Figma render.
"""
from pathlib import Path
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

OUT=Path("docs/Navicon_Radar_Smeny_Presentation.pdf")
OUT.parent.mkdir(parents=True,exist_ok=True)
font="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
bold="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
pdfmetrics.registerFont(TTFont("DVS",font))
pdfmetrics.registerFont(TTFont("DVS-B",bold))
W,H=960,540
NAVY="#0C1732"; WHITE="#FFFFFF"; BG="#F4F8FF"; BLUE="#2563EB"
ORANGE="#FF942F"; MUTED="#627492"; PALE="#E4EEFF"; GREEN="#20A66A"
c=canvas.Canvas(str(OUT),pagesize=(W,H),pageCompression=1)
c.setTitle("Радар смены — Navicon AI Fest, кейс №1")
c.setAuthor("ExperienceIV")
def rect(x,y,w,h,color,r=0):
 c.setFillColor(color)
 if r: c.roundRect(x,H-y-h,w,h,r,stroke=0,fill=1)
 else:c.rect(x,H-y-h,w,h,stroke=0,fill=1)
def text(x,y,words,size=17,col=NAVY,b=False):
 c.setFont("DVS-B" if b else "DVS",size);c.setFillColor(col)
 c.drawString(x,H-y-size,words)
def wrap(s,width,size=16):
 import textwrap
 res=[]
 for part in s.split("\n"):
  if not part:res.append("");continue
  line=""
  for word in part.split():
   trial=(line+" "+word).strip()
   if pdfmetrics.stringWidth(trial,"DVS",size)>width and line:res.append(line);line=word
   else:line=trial
  if line:res.append(line)
 return res
def paragraph(x,y,s,width,size=16,col=MUTED,leading=1.45):
 for i,line in enumerate(wrap(s,width,size)):text(x,y+i*size*leading,line,size,col)
def base(title,n,dark=False):
 rect(0,0,W,H,NAVY if dark else BG)
 rect(46,47,6,32,ORANGE,3)
 text(67,43,title,27,WHITE if dark else NAVY,True)
 rect(46,480,868,1,"#26395A" if dark else "#DAE6FB")
 text(852,494,f"{n:02d} / 10",12,PALE if dark else MUTED)
def box(x,y,w,h,title,body,accent=BLUE):
 rect(x,y,w,h,WHITE,13);rect(x+14,y+18,5,29,accent,2)
 text(x+31,y+18,title,17,NAVY,True);paragraph(x+31,y+58,body,w-54,13)
def nextpage():c.showPage()

rect(0,0,W,H,NAVY);rect(55,85,7,143,ORANGE,3)
text(82,83,"РАДАР СМЕНЫ",51,WHITE,True)
text(85,168,"Интеллектуальный диспетчер обращений",26,PALE,True)
paragraph(85,264,"От сообщения сотрудника — к обоснованному назначению и контролируемому завершению.",775,20,WHITE)
rect(85,405,750,51,"#182B4B",12)
text(104,420,"NAVICON AI FEST   /   КЕЙС № 1   /   ЛОКАЛЬНЫЙ ПИЛОТ",16,ORANGE,True);nextpage()

base("Проблема: обращения теряются в потоке",2)
box(45,165,275,223,"Неструктурированный вход","Сотрудники пишут свободным текстом. Контекст и масштаб проблемы могут быть неполными.",ORANGE)
box(343,165,275,223,"Неравномерная нагрузка","Свободный специалист не всегда компетентен. Занятость необходимо учитывать.")
box(641,165,275,223,"Непрозрачные решения","Без истории трудно объяснить приоритет, назначение и действия.",GREEN)
text(72,425,"Нужна единая система: принять → понять → распределить → проконтролировать",17,NAVY,True);nextpage()

base("Решение: жизненный цикл заявки",3)
phases=["Приём","Анализ","Приоритет","Подбор","Работа","Итог"]
for i,name in enumerate(phases):
 x=43+i*154
 rect(x,180,139,158,WHITE if i%2==0 else PALE,12)
 text(x+14,203,f"{i+1:02d}",34,ORANGE if i==2 else BLUE,True)
 text(x+12,282,name,17,NAVY,True)
 if i<5:text(x+140,244,"›",25,BLUE,True)
paragraph(57,385,"Каждый переход фиксируется. Если информации или кандидатов недостаточно, заявка остаётся под контролем диспетчера.",845,17);nextpage()

base("Приоритет по правилу И-5",4)
box(45,169,275,225,"ВЫСОКИЙ","Все отгрузки площадки стоят И затронуты три или более сотрудников.",ORANGE)
box(343,169,275,225,"СРЕДНИЙ","Заблокирована хотя бы одна отгрузка ИЛИ затронуты три или более сотрудников.")
box(641,169,275,225,"ОБЫЧНЫЙ","Остальные случаи. Слово «срочно» само по себе приоритет не повышает.",GREEN)
text(75,432,"Приоритет считается кодом и допускает проверку оснований.",19,NAVY,True);nextpage()

base("Как выбирается специалист",5)
box(46,159,425,245,"Сначала фильтр допустимости","Компетенция, активность, смена, доступность, ёмкость и лимит параллельной работы.",ORANGE)
box(494,159,425,245,"Затем оценка нагрузки","Нагрузка относительно ёмкости, время последнего принятого назначения и стабильный ID.")
paragraph(66,430,"Предложение резервирует ресурс. Отказ или истечение снимают резерв.",825,18,NAVY);nextpage()

base("Три роли — одна история заявки",6)
box(47,166,275,229,"Диспетчер","Очередь, приоритет, кандидаты, основания и сигналы ожидания.",ORANGE)
box(343,166,275,229,"Специалист","Принятие и отказ, начало работы, завершение с комментарием.")
box(639,166,275,229,"Автор обращения","Статус, уточнения, рекомендации, подтверждение результата.",GREEN)
text(105,426,"Каждому участнику — нужные действия и прозрачный статус.",18,NAVY,True);nextpage()

base("Архитектура автономного пилота",7)
rect(45,166,230,69,WHITE,12);text(62,186,"Сообщения / Excel",17,NAVY,True)
text(286,182,"→",26,BLUE,True)
rect(324,166,278,69,PALE,12);text(346,186,"Python / HTTP / правила",18,NAVY,True)
text(608,182,"→",26,BLUE,True)
rect(647,166,269,69,WHITE,12);text(667,186,"Роли и интерфейс",18,NAVY,True)
text(451,243,"↕",32,BLUE,True)
rect(387,303,180,63,WHITE,12);text(427,320,"SQLite",23,NAVY,True)
rect(326,399,300,52,NAVY,12);text(346,412,"Live LLM API — опция",17,WHITE,True)
paragraph(61,455,"Demo: без LLM, облака и внешних отправок. Live: адаптер не проверен на реальном провайдере.",835,12);nextpage()

base("Проверки и исходные материалы",8)
metrics=[("30","исходных сообщений"),("6","групп"),("6","инструкций"),("46","тестов в отчёте")]
for i,(n,label) in enumerate(metrics):
 x=46+i*227
 rect(x,164,210,181,WHITE,13);text(x+24,184,n,55,ORANGE if i==3 else BLUE,True)
 paragraph(x+24,280,label,164,15,NAVY)
rect(46,390,865,68,NAVY,12)
paragraph(71,410,"CI: unit tests + compileall прошли на Python 3.11 / 3.12 / 3.13 / 3.14.",806,17,WHITE);nextpage()

base("Живое демо: от заявки до результата",9)
rows=[
 ("01","Новая заявка","Документ не проводится; машина не может уехать"),
 ("02","Маршрутизация","Средний приоритет, профильный специалист"),
 ("03","Принятие","Задача принята; загрузка обновляется"),
 ("04","Завершение","Комментарий, статус и уведомление")]
for i,(n,title,body) in enumerate(rows):
 y=130+i*85;rect(47,y,868,70,WHITE if i%2==0 else PALE,11)
 text(67,y+16,n,25,BLUE,True);text(134,y+12,title,18,NAVY,True)
 paragraph(418,y+15,body,465,13,MUTED);nextpage()

base("Итог: проверяемое решение",10,True)
text(82,164,"Понятные правила.",40,WHITE,True)
text(82,234,"Управляемая нагрузка.",40,WHITE,True)
text(82,304,"Прозрачная история.",40,WHITE,True)
rect(75,391,811,66,"#1A3051",12)
paragraph(98,405,"Следующий этап: интеграция с 1С, авторизация, реальные замеры и проверка live LLM.",755,15,PALE)
text(83,461,"Navicon AI Fest · Кейс №1 · Радар смены",13,ORANGE,True);nextpage()
c.save()
print(OUT)
