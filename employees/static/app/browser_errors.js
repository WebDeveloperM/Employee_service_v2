/*
 * Браузернинг инглизча хатолари — ўзбекчага.
 *
 * Саҳифалар хатони showToast(error.message) билан кўрсатади. Тармоқ узилса fetch «Failed to fetch» (Chrome),
 * «NetworkError when attempting to fetch resource.» (Firefox) ёки «Load failed» (Safari) беради; сервер JSON ўрнига
 * HTML қайтарса (масалан, nginx нинг 502 саҳифаси) response.json() «Unexpected token '<' …» беради. Шу скрипт бу
 * хатоларнинг матнини ўзбекча қилади (лотин тилида уни latin.js ўгиради), турини (TypeError/SyntaxError) эса сақлайди.
 */
(function (window) {
    'use strict';

    var NETWORK_ERROR = 'Сервер билан алоқа йўқ. Тармоқни текширинг ва қайта уриниб кўринг.';
    var NOT_JSON_ERROR = 'Сервер кутилмаган жавоб қайтарди. Бироздан кейин қайта уриниб кўринг.';

    if (typeof window.fetch === 'function') {
        var nativeFetch = window.fetch;
        window.fetch = function () {
            return nativeFetch.apply(window, arguments).catch(function (error) {
                // AbortError (сўров атайлаб тўхтатилган) ўзгармайди: у TypeError эмас.
                if (error && error.name === 'TypeError') {
                    throw new TypeError(NETWORK_ERROR);
                }
                throw error;
            });
        };
    }

    var ResponseClass = window.Response;
    if (ResponseClass && ResponseClass.prototype && typeof ResponseClass.prototype.json === 'function') {
        var nativeJson = ResponseClass.prototype.json;
        ResponseClass.prototype.json = function () {
            return nativeJson.apply(this, arguments).catch(function (error) {
                if (error && error.name === 'SyntaxError') {
                    throw new SyntaxError(NOT_JSON_ERROR);
                }
                throw error;
            });
        };
    }
})(window);
