/*
 * Сайтнинг «Özbek (lotin)» тили (янги алифбо: Ö ö, Ğ ğ, Ş ş, Ç ç).
 *
 * Сайт матнлари шаблонларда кирилл ёзувида. <html lang="uz-Latn"> бўлса (es_lang=latn cookie), шу скрипт саҳифадаги
 * матнни (ва JS кейин қўшган матнни ҳам — MutationObserver) лотинчага ўгиради. Ўгириш қоидалари employees/latin.py
 * билан бир хил (test_latin.py иккаласини бир хил мисолларда текширади).
 *
 * Маълумот (ходим исми, лавозими, цех, бўлим, тоифалар, иш тартиби) автоматик ўгирилмайди: базадаги лотинча қиймати
 * (first_name_latin, name_latin, …) киритилган бўлса — ўша, киритилмаган бўлса — кириллчаси ўзгармай чиқади. Улар
 * луғатдан олинади: API жавобларидаги «X» ва «X_latin» жуфтлари (collect) ва сервер берган луғат (#latin-overrides).
 * Луғатдаги қиймат якуний: у қайта ўгирилмайди, фақат атрофидаги сайт матни ўгирилади.
 *
 * Тегилмайдиганлар: формадаги майдон қийматлари (бу маълумот — у кириллча сақланади), <script>, <style>, <textarea>,
 * <code>, <pre> ва data-no-translit белгили элементлар. Фақат кўриш учун очилган формада (data-translit-values)
 * ўчирилган (disabled — серверга юборилмайдиган) майдонлар ҳам ўгирилади.
 */
(function (window, document) {
    'use strict';

    var COOKIE = 'es_lang';
    var CYRILLIC = /[Ѐ-ӿ]/;
    var VOWELS = 'аеёиоуэюяўы';
    var YE_AFTER = VOWELS + 'ъь';   // «е» шулардан кейин ва сўз бошида «ye»: Мустафоев → Mustafoyev
    var LETTERS = {
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'ё': 'yo', 'ж': 'j', 'з': 'z', 'и': 'i', 'й': 'y',
        'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
        'ф': 'f', 'х': 'x', 'ч': 'ç', 'ш': 'ş', 'ъ': "'", 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
        'ў': 'ö', 'қ': 'q', 'ғ': 'ğ', 'ҳ': 'h',
        'ы': 'i', 'щ': 'şç'   // рус тилидаги сўзлар учун
    };

    function isAlpha(char) {
        return !!char && char.toLowerCase() !== char.toUpperCase();
    }

    function isUpper(char) {
        return isAlpha(char) && char === char.toUpperCase();
    }

    // «ЁҚУБОВ» → YO, «Ёқубов» → Yo: қўшни ҳарф ҳам катта бўлса, икки ҳарфли товуш тўлиқ катта ёзилади.
    function allCapsWord(text, index) {
        var following = text.charAt(index + 1);
        if (isAlpha(following)) {
            return isUpper(following);
        }
        return index > 0 && isUpper(text.charAt(index - 1));
    }

    function toLatin(text) {
        text = text === null || text === undefined ? '' : String(text);
        if (!CYRILLIC.test(text)) {
            return text;
        }
        var result = '';
        for (var index = 0; index < text.length; index++) {
            var char = text.charAt(index);
            var lower = char.toLowerCase();
            var previous = index > 0 ? text.charAt(index - 1).toLowerCase() : '';
            var latin;
            if (lower === 'е') {
                latin = !isAlpha(previous) || YE_AFTER.indexOf(previous) !== -1 ? 'ye' : 'e';
            } else if (lower === 'ц') {
                latin = previous && VOWELS.indexOf(previous) !== -1 ? 'ts' : 's';   // Цех → Sex, лицей → litsey
            } else if (Object.prototype.hasOwnProperty.call(LETTERS, lower)) {
                latin = LETTERS[lower];
            } else {
                result += char;
                continue;
            }
            if (char !== lower && latin) {
                latin = latin.length > 1 && allCapsWord(text, index)
                    ? latin.toUpperCase()
                    : latin.charAt(0).toUpperCase() + latin.slice(1);
            }
            result += latin;
        }
        return result;
    }

    // ---- Базадаги лотинча қийматлар (кириллча матн → лотинча) ----
    var overrides = new Map();
    var overridePattern = null;
    var overridesChanged = false;

    function squeeze(text) {
        return String(text === null || text === undefined ? '' : text).replace(/\s+/g, ' ').trim();
    }

    // latin бўш бўлса — лотинчаси киритилмаган маълумот: кириллчаси ўзгармай қолади (лекин бошқа ёзувдаги
    // киритилган лотинчасининг ўрнини эгалламайди: бир хил кириллча матн — бир хил лотинча).
    function register(cyrillic, latin) {
        cyrillic = squeeze(cyrillic);
        latin = squeeze(latin) || cyrillic;
        if (cyrillic.length < 2 || !CYRILLIC.test(cyrillic) || overrides.get(cyrillic) === latin
            || (latin === cyrillic && overrides.has(cyrillic))) {
            return;
        }
        overrides.set(cyrillic, latin);
        overridesChanged = true;
    }

    function escapeRegExp(text) {
        return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    }

    // Фақат бутун сўз(лар) алмашади: «Али» луғатда бўлса ҳам «Алишер» ўзгармайди. Узуни олдин: «Фазилов Акбар» → бир бутун.
    function overridesRegExp() {
        if (overridesChanged) {
            var keys = Array.from(overrides.keys()).sort(function (a, b) { return b.length - a.length; });
            overridePattern = keys.length
                ? new RegExp('(?<![\\p{L}\\p{N}])(?:' + keys.map(function (key) {
                    return escapeRegExp(key).replace(/ /g, '\\s+');
                }).join('|') + ')(?![\\p{L}\\p{N}])', 'gu')
                : null;
            overridesChanged = false;
        }
        return overridePattern;
    }

    // Луғатдаги қиймат якуний (қайта ўгирилмайди), орасидаги сайт матни ўгирилади. Луғат сўзлари бутун сўз бўлгани
    // учун бўлаклар чегарасида ҳарф йўқ: «е» ва «ц» қоидалари бутун матндагидек ишлайди.
    function convert(text) {
        text = text === null || text === undefined ? '' : String(text);
        if (!CYRILLIC.test(text)) {
            return text;
        }
        var pattern = overridesRegExp();
        if (!pattern) {
            return toLatin(text);
        }
        var result = '';
        var last = 0;
        var match;
        pattern.lastIndex = 0;
        while ((match = pattern.exec(text))) {
            var value = overrides.get(squeeze(match[0]));
            result += toLatin(text.slice(last, match.index)) + (value === undefined ? toLatin(match[0]) : value);
            last = match.index + match[0].length;
        }
        return result + toLatin(text.slice(last));
    }

    // API жавобидаги {X: 'кирилл', X_latin: 'lotin'} жуфтлари луғатга тушади (ходим, цех, бўлим, тоифа…);
    // X_latin бўш бўлса ҳам: унда X кириллчасича қолади.
    function collect(data, depth) {
        depth = depth || 0;
        if (!active || !data || typeof data !== 'object' || depth > 8) {
            return;
        }
        if (Array.isArray(data)) {
            for (var index = 0; index < data.length; index++) {
                collect(data[index], depth + 1);
            }
            return;
        }
        Object.keys(data).forEach(function (key) {
            var value = data[key];
            if (typeof value === 'string') {
                if (key.length > 6 && key.slice(-6) === '_latin' && typeof data[key.slice(0, -6)] === 'string') {
                    register(data[key.slice(0, -6)], value);
                }
            } else if (value && typeof value === 'object') {
                collect(value, depth + 1);
            }
        });
    }

    // ---- Саҳифа матнини ўгириш ----
    var SKIP = 'script,style,textarea,noscript,code,pre,[data-no-translit],[contenteditable=""],[contenteditable="true"]';
    var ATTRIBUTES = ['placeholder', 'title', 'aria-label', 'alt'];

    function convertTextNode(node, ancestorsChecked) {
        var text = node.data;
        if (!CYRILLIC.test(text)) {
            return;
        }
        if (!ancestorsChecked) {
            var parent = node.parentElement;
            if (!parent || parent.closest(SKIP)) {
                return;
            }
        }
        var converted = convert(text);
        if (converted !== text) {
            node.data = converted;
        }
    }

    // Фақат ўзгарса ёзилади: луғатдаги кириллча маълумот ўгирилгандан кейин ҳам қолади, setAttribute эса қиймат
    // ўзгармаса ҳам MutationObserver ни қайта чақиради — ҳар сафар ёзилса, саҳифа чексиз айланиб қотади.
    function convertAttribute(element, name) {
        var value = element.getAttribute(name);
        if (value && CYRILLIC.test(value)) {
            var converted = convert(value);
            if (converted !== value) {
                element.setAttribute(name, converted);
            }
        }
    }

    function convertElement(element) {
        for (var index = 0; index < ATTRIBUTES.length; index++) {
            convertAttribute(element, ATTRIBUTES[index]);
        }
        // Кўриш саҳифасидаги ўчирилган майдонлар: улар серверга юборилмайди, шунинг учун қийматини кўрсатиш учун ўгирса бўлади.
        if (element.tagName === 'INPUT' && element.disabled && element.type !== 'hidden'
            && CYRILLIC.test(element.value) && element.closest('[data-translit-values]')) {
            var converted = convert(element.value);
            if (converted !== element.value) {
                element.value = converted;
            }
        }
    }

    function walk(root) {
        if (!root) {
            return;
        }
        if (root.nodeType === 3) {
            convertTextNode(root, false);
            return;
        }
        if (root.nodeType !== 1 && root.nodeType !== 9 && root.nodeType !== 11) {
            return;
        }
        if (root.nodeType === 1) {
            if (root.closest(SKIP)) {
                return;
            }
            convertElement(root);
        }
        var walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
            acceptNode: function (node) {
                return node.nodeType === 1 && node.matches(SKIP) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
            },
        });
        var node;
        while ((node = walker.nextNode())) {
            if (node.nodeType === 3) {
                convertTextNode(node, true);
            } else {
                convertElement(node);
            }
        }
    }

    function onMutations(records) {
        for (var index = 0; index < records.length; index++) {
            var record = records[index];
            if (record.type === 'childList') {
                for (var added = 0; added < record.addedNodes.length; added++) {
                    walk(record.addedNodes[added]);
                }
            } else if (record.type === 'characterData') {
                convertTextNode(record.target, false);
            } else if (record.type === 'attributes' && !record.target.closest(SKIP)) {
                convertAttribute(record.target, record.attributeName);
            }
        }
    }

    function readOverrides(id) {
        var element = document.getElementById(id);
        if (!element) {
            return;
        }
        try {
            var data = JSON.parse(element.textContent) || {};
            Object.keys(data).forEach(function (key) { register(key, data[key]); });
        } catch (error) {
            // Луғат бузилган бўлса ҳам саҳифа автоматик ўгириш билан ишлайверади.
        }
    }

    function setLanguage(lang) {
        var value = lang === 'latn' ? 'latn' : 'cyrl';
        document.cookie = COOKIE + '=' + value + '; path=/; max-age=31536000; SameSite=Lax';
        window.location.reload();
    }

    // Сайт саҳифаларида тилни сервер <html lang> да айтади (uz-Cyrl / uz-Latn). Админ панели (lang="en-us") ва хато
    // саҳифалари (lang="uz"; 500 саҳифаси сўровсиз чизилади) буни билмайди: улар учун танлов es_lang cookie дан олинади.
    var htmlLang = document.documentElement.getAttribute('lang') || '';
    var active = htmlLang === 'uz-Latn'
        || (htmlLang !== 'uz-Cyrl' && new RegExp('(?:^|;\\s*)' + COOKIE + '=latn(?:;|$)').test(document.cookie));

    window.Latin = {
        active: active,
        toLatin: toLatin,
        register: register,
        collect: collect,
        setLanguage: setLanguage,
        // JS ўзи кўрсатадиган матн учун (DOM дан ташқари): лотин тилида ўгиради, кириллда ўзгармайди.
        text: function (value) {
            return active ? convert(value) : (value === null || value === undefined ? '' : String(value));
        },
    };

    if (!active) {
        return;
    }

    readOverrides('latin-overrides');
    readOverrides('latin-page-overrides');
    // Скрипт <head> да: кейин ўқиладиган ҳар бир элемент экранга чиқишидан олдин ўгирилади (ва JS қўшгани ҳам).
    new MutationObserver(onMutations).observe(document.documentElement, {
        childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRIBUTES,
    });
    walk(document.documentElement);
    document.addEventListener('DOMContentLoaded', function () {
        walk(document.documentElement);
    });

    // alert/confirm/prompt ойналаридаги хабар ҳам (prompt нинг бошланғич қиймати — маълумот, тегилмайди).
    ['alert', 'confirm', 'prompt'].forEach(function (name) {
        var original = window[name];
        if (typeof original !== 'function') {
            return;
        }
        window[name] = function (message) {
            var args = Array.prototype.slice.call(arguments);
            if (typeof message === 'string') {
                args[0] = convert(message);
            }
            return original.apply(window, args);
        };
    });
})(window, document);
