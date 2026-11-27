// Emergency phrase card. Point at the line, or read it aloud.
//
// STATUS: translations drafted by Claude (an AI), NOT checked by a native speaker.
// Short, plain sentences were chosen so that errors are unlikely to change the meaning,
// but treat every line as unverified until someone fluent has reviewed it.
// ru_say is a rough English-letter pronunciation for the Russian line.
(function (root) {
  const LANGS = { en: "English", es: "Español", fr: "Français", it: "Italiano", de: "Deutsch", ru: "Русский" };
  const P = (group, en, es, fr, it, de, ru, ru_say) => ({ group, en, es, fr, it, de, ru, ru_say });
  const PHRASES = [
    P("Emergency", "Help!", "¡Ayuda!", "Au secours !", "Aiuto!", "Hilfe!", "Помогите!", "pa-ma-GEE-tye"),
    P("Emergency", "I need help.", "Necesito ayuda.", "J'ai besoin d'aide.", "Ho bisogno di aiuto.", "Ich brauche Hilfe.", "Мне нужна помощь.", "mnye noozh-NA PO-mashch"),
    P("Emergency", "Call an ambulance.", "Llame a una ambulancia.", "Appelez une ambulance.", "Chiami un'ambulanza.", "Rufen Sie einen Krankenwagen.", "Вызовите скорую помощь.", "VY-za-vee-tye SKO-roo-yu PO-mashch"),
    P("Emergency", "Call the police.", "Llame a la policía.", "Appelez la police.", "Chiami la polizia.", "Rufen Sie die Polizei.", "Вызовите полицию.", "VY-za-vee-tye pa-LEE-tsi-yu"),
    P("Emergency", "Fire!", "¡Fuego!", "Au feu !", "Al fuoco!", "Feuer!", "Пожар!", "pa-ZHAR"),
    P("Emergency", "Danger.", "Peligro.", "Danger.", "Pericolo.", "Gefahr.", "Опасно.", "a-PAS-na"),
    P("Emergency", "We must leave now.", "Tenemos que irnos ahora.", "Nous devons partir maintenant.", "Dobbiamo andare via adesso.", "Wir müssen jetzt gehen.", "Нам нужно уходить сейчас.", "nam NOOZH-na oo-kha-DEET' see-CHAS"),
    P("Emergency", "Is it safe here?", "¿Es seguro aquí?", "Est-ce que c'est sûr ici ?", "È sicuro qui?", "Ist es hier sicher?", "Здесь безопасно?", "zdyes' bye-za-PAS-na"),
    P("Emergency", "I am lost.", "Estoy perdido.", "Je suis perdu.", "Mi sono perso.", "Ich habe mich verirrt.", "Я заблудился.", "ya za-bloo-DEEL-sya"),
    P("Emergency", "Please help my child.", "Por favor, ayude a mi hijo.", "S'il vous plaît, aidez mon enfant.", "Per favore, aiuti mio figlio.", "Bitte helfen Sie meinem Kind.", "Пожалуйста, помогите моему ребёнку.", "pa-ZHAL-sta pa-ma-GEE-tye ma-ye-MOO rye-BYON-koo"),

    P("Medical", "I need a doctor.", "Necesito un médico.", "J'ai besoin d'un médecin.", "Ho bisogno di un medico.", "Ich brauche einen Arzt.", "Мне нужен врач.", "mnye NOO-zhen vrach"),
    P("Medical", "Where is the hospital?", "¿Dónde está el hospital?", "Où est l'hôpital ?", "Dov'è l'ospedale?", "Wo ist das Krankenhaus?", "Где больница?", "gdye bal'-NEE-tsa"),
    P("Medical", "He is not breathing.", "No respira.", "Il ne respire pas.", "Non respira.", "Er atmet nicht.", "Он не дышит.", "on nye DY-sheet"),
    P("Medical", "She is unconscious.", "Está inconsciente.", "Elle est inconsciente.", "È priva di sensi.", "Sie ist bewusstlos.", "Она без сознания.", "a-NA byez saz-NA-nee-ya"),
    P("Medical", "He is bleeding.", "Está sangrando.", "Il saigne.", "Sta sanguinando.", "Er blutet.", "У него кровотечение.", "oo nye-VO kra-va-tye-CHE-nee-ye"),
    P("Medical", "I am injured.", "Estoy herido.", "Je suis blessé.", "Sono ferito.", "Ich bin verletzt.", "Я ранен.", "ya RA-nyen"),
    P("Medical", "It hurts here.", "Me duele aquí.", "J'ai mal ici.", "Mi fa male qui.", "Es tut hier weh.", "У меня болит здесь.", "oo mye-NYA ba-LEET zdyes'"),
    P("Medical", "I am sick.", "Estoy enfermo.", "Je suis malade.", "Sto male.", "Ich bin krank.", "Я болен.", "ya BO-lyen"),
    P("Medical", "I am allergic to this.", "Soy alérgico a esto.", "Je suis allergique à ça.", "Sono allergico a questo.", "Ich bin dagegen allergisch.", "У меня на это аллергия.", "oo mye-NYA na E-ta al-lyer-GEE-ya"),
    P("Medical", "I am diabetic.", "Soy diabético.", "Je suis diabétique.", "Sono diabetico.", "Ich bin Diabetiker.", "У меня диабет.", "oo mye-NYA dee-a-BYET"),
    P("Medical", "I need this medicine.", "Necesito este medicamento.", "J'ai besoin de ce médicament.", "Ho bisogno di questo farmaco.", "Ich brauche dieses Medikament.", "Мне нужно это лекарство.", "mnye NOOZH-na E-ta lye-KARST-va"),
    P("Medical", "She is pregnant.", "Está embarazada.", "Elle est enceinte.", "È incinta.", "Sie ist schwanger.", "Она беременна.", "a-NA bye-RYE-mye-na"),
    P("Medical", "A snake bit me.", "Me mordió una serpiente.", "Un serpent m'a mordu.", "Mi ha morso un serpente.", "Eine Schlange hat mich gebissen.", "Меня укусила змея.", "mye-NYA oo-koo-SEE-la zmye-YA"),
    P("Medical", "Is there a pharmacy?", "¿Hay una farmacia?", "Y a-t-il une pharmacie ?", "C'è una farmacia?", "Gibt es eine Apotheke?", "Здесь есть аптека?", "zdyes' yest' ap-TYE-ka"),

    P("Water and food", "Water, please.", "Agua, por favor.", "De l'eau, s'il vous plaît.", "Acqua, per favore.", "Wasser, bitte.", "Воды, пожалуйста.", "va-DY pa-ZHAL-sta"),
    P("Water and food", "Is this water safe to drink?", "¿Se puede beber esta agua?", "Cette eau est-elle potable ?", "Quest'acqua è potabile?", "Kann man dieses Wasser trinken?", "Эту воду можно пить?", "E-too VO-doo MOZH-na peet'"),
    P("Water and food", "Where can I find water?", "¿Dónde puedo encontrar agua?", "Où puis-je trouver de l'eau ?", "Dove posso trovare dell'acqua?", "Wo finde ich Wasser?", "Где найти воду?", "gdye nai-TEE VO-doo"),
    P("Water and food", "I am hungry.", "Tengo hambre.", "J'ai faim.", "Ho fame.", "Ich habe Hunger.", "Я голоден.", "ya GO-la-dyen"),
    P("Water and food", "We need food.", "Necesitamos comida.", "Nous avons besoin de nourriture.", "Abbiamo bisogno di cibo.", "Wir brauchen Essen.", "Нам нужна еда.", "nam noozh-NA ye-DA"),
    P("Water and food", "Can I eat this?", "¿Puedo comer esto?", "Est-ce que je peux manger ça ?", "Posso mangiare questo?", "Kann ich das essen?", "Это можно есть?", "E-ta MOZH-na yest'"),
    P("Water and food", "I cannot eat this.", "No puedo comer esto.", "Je ne peux pas manger ça.", "Non posso mangiare questo.", "Ich kann das nicht essen.", "Мне нельзя это есть.", "mnye nyel'-ZYA E-ta yest'"),
    P("Water and food", "We need fuel.", "Necesitamos combustible.", "Nous avons besoin de carburant.", "Abbiamo bisogno di carburante.", "Wir brauchen Treibstoff.", "Нам нужно топливо.", "nam NOOZH-na TOP-lee-va"),

    P("Shelter and directions", "Where is shelter?", "¿Dónde hay refugio?", "Où y a-t-il un abri ?", "Dov'è un riparo?", "Wo gibt es Schutz?", "Где укрытие?", "gdye oo-KRY-tee-ye"),
    P("Shelter and directions", "Can we stay here tonight?", "¿Podemos quedarnos aquí esta noche?", "Pouvons-nous rester ici cette nuit ?", "Possiamo restare qui stanotte?", "Können wir heute Nacht hier bleiben?", "Можно нам остаться здесь на ночь?", "MOZH-na nam as-TAT'-sya zdyes' na noch"),
    P("Shelter and directions", "Where are we?", "¿Dónde estamos?", "Où sommes-nous ?", "Dove siamo?", "Wo sind wir?", "Где мы находимся?", "gdye my na-KHO-deem-sya"),
    P("Shelter and directions", "Please show me on the map.", "Muéstremelo en el mapa, por favor.", "Montrez-moi sur la carte, s'il vous plaît.", "Me lo mostri sulla mappa, per favore.", "Zeigen Sie es mir bitte auf der Karte.", "Покажите на карте, пожалуйста.", "pa-ka-ZHEE-tye na KAR-tye pa-ZHAL-sta"),
    P("Shelter and directions", "Which way is the road?", "¿Por dónde está la carretera?", "Par où est la route ?", "Da che parte è la strada?", "In welcher Richtung ist die Straße?", "В какой стороне дорога?", "f ka-KOY sta-ra-NYE da-RO-ga"),
    P("Shelter and directions", "How far is the nearest town?", "¿A qué distancia está el pueblo más cercano?", "À quelle distance est la ville la plus proche ?", "Quanto dista il paese più vicino?", "Wie weit ist der nächste Ort?", "Как далеко ближайший город?", "kak da-lye-KO blee-ZHAI-shee GO-rat"),
    P("Shelter and directions", "Left.", "Izquierda.", "À gauche.", "Sinistra.", "Links.", "Налево.", "na-LYE-va"),
    P("Shelter and directions", "Right.", "Derecha.", "À droite.", "Destra.", "Rechts.", "Направо.", "na-PRA-va"),
    P("Shelter and directions", "Straight ahead.", "Todo recto.", "Tout droit.", "Sempre dritto.", "Geradeaus.", "Прямо.", "PRYA-ma"),
    P("Shelter and directions", "Is the road open?", "¿Está abierta la carretera?", "La route est-elle ouverte ?", "La strada è aperta?", "Ist die Straße offen?", "Дорога открыта?", "da-RO-ga at-KRY-ta"),
    P("Shelter and directions", "My car broke down.", "Mi coche se averió.", "Ma voiture est en panne.", "La mia macchina è in panne.", "Mein Auto hat eine Panne.", "Моя машина сломалась.", "ma-YA ma-SHEE-na sla-MA-las'"),
    P("Shelter and directions", "It is very cold.", "Hace mucho frío.", "Il fait très froid.", "Fa molto freddo.", "Es ist sehr kalt.", "Очень холодно.", "O-chen' KHO-lad-na"),

    P("People", "I do not understand.", "No entiendo.", "Je ne comprends pas.", "Non capisco.", "Ich verstehe nicht.", "Я не понимаю.", "ya nye pa-nee-MA-yu"),
    P("People", "Do you speak English?", "¿Habla inglés?", "Parlez-vous anglais ?", "Parla inglese?", "Sprechen Sie Englisch?", "Вы говорите по-английски?", "vy ga-va-REE-tye pa an-GLEE-skee"),
    P("People", "Please speak slowly.", "Hable despacio, por favor.", "Parlez lentement, s'il vous plaît.", "Parli lentamente, per favore.", "Bitte sprechen Sie langsam.", "Говорите медленно, пожалуйста.", "ga-va-REE-tye MYED-lye-na pa-ZHAL-sta"),
    P("People", "Please write it down.", "Escríbalo, por favor.", "Écrivez-le, s'il vous plaît.", "Lo scriva, per favore.", "Bitte schreiben Sie es auf.", "Напишите, пожалуйста.", "na-pee-SHEE-tye pa-ZHAL-sta"),
    P("People", "I am American.", "Soy estadounidense.", "Je suis américain.", "Sono americano.", "Ich bin Amerikaner.", "Я американец.", "ya a-mye-ree-KA-nyets"),
    P("People", "I have children with me.", "Tengo niños conmigo.", "J'ai des enfants avec moi.", "Ho dei bambini con me.", "Ich habe Kinder bei mir.", "Со мной дети.", "sa MNOY DYE-tee"),
    P("People", "I am looking for my family.", "Busco a mi familia.", "Je cherche ma famille.", "Cerco la mia famiglia.", "Ich suche meine Familie.", "Я ищу свою семью.", "ya ee-SHCHOO sva-YU sye-MYU"),
    P("People", "We mean no harm.", "No queremos hacer daño.", "Nous ne voulons faire de mal à personne.", "Non vogliamo fare del male.", "Wir wollen niemandem schaden.", "Мы не причиним вреда.", "my nye pree-chee-NEEM vrye-DA"),
    P("People", "Can I use your phone?", "¿Puedo usar su teléfono?", "Puis-je utiliser votre téléphone ?", "Posso usare il suo telefono?", "Darf ich Ihr Telefon benutzen?", "Можно позвонить с вашего телефона?", "MOZH-na paz-va-NEET' s VA-she-va tye-lye-FO-na"),
    P("People", "Where is the church?", "¿Dónde está la iglesia?", "Où est l'église ?", "Dov'è la chiesa?", "Wo ist die Kirche?", "Где церковь?", "gdye TSER-kaf'"),
    P("People", "I need a priest.", "Necesito un sacerdote.", "J'ai besoin d'un prêtre.", "Ho bisogno di un sacerdote.", "Ich brauche einen Priester.", "Мне нужен священник.", "mnye NOO-zhen svya-SHCHEN-neek"),

    P("Basics", "Yes.", "Sí.", "Oui.", "Sì.", "Ja.", "Да.", "da"),
    P("Basics", "No.", "No.", "Non.", "No.", "Nein.", "Нет.", "nyet"),
    P("Basics", "Please.", "Por favor.", "S'il vous plaît.", "Per favore.", "Bitte.", "Пожалуйста.", "pa-ZHAL-sta"),
    P("Basics", "Thank you.", "Gracias.", "Merci.", "Grazie.", "Danke.", "Спасибо.", "spa-SEE-ba"),
    P("Basics", "Stop.", "Alto.", "Arrêtez.", "Fermo.", "Halt.", "Стойте.", "STOY-tye"),
    P("Basics", "Wait.", "Espere.", "Attendez.", "Aspetti.", "Warten Sie.", "Подождите.", "pa-dazh-DEE-tye"),
    P("Basics", "How much does it cost?", "¿Cuánto cuesta?", "Combien ça coûte ?", "Quanto costa?", "Was kostet das?", "Сколько это стоит?", "SKOL'-ka E-ta STO-eet"),
    P("Basics", "I can trade for it.", "Puedo hacer un trueque.", "Je peux faire un échange.", "Posso fare uno scambio.", "Ich kann dafür tauschen.", "Я могу обменять.", "ya ma-GOO ab-mye-NYAT'"),
    P("Basics", "Today.", "Hoy.", "Aujourd'hui.", "Oggi.", "Heute.", "Сегодня.", "sye-VOD-nya"),
    P("Basics", "Tomorrow.", "Mañana.", "Demain.", "Domani.", "Morgen.", "Завтра.", "ZAF-tra"),
  ];
  const api = { LANGS, PHRASES, REVIEWED: false };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.PhraseCard = api;
})(typeof window !== "undefined" ? window : globalThis);
