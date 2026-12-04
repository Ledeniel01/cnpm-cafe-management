/**
 * reports.js — vẽ biểu đồ tỷ lệ món bán theo số lượng (Chart.js) cho trang Báo cáo.
 * Dữ liệu do server tính sẵn và nhúng trong <script id="item-share-data" type="application/json">.
 */
(function () {
  'use strict';

  var dataEl = document.getElementById('item-share-data');
  var canvas = document.getElementById('item-share-chart');
  if (!dataEl || !canvas) {
    return;
  }

  if (typeof window.Chart === 'undefined') {
    var fallback = document.getElementById('chart-fallback');
    if (fallback) { fallback.classList.remove('d-none'); }
    canvas.parentNode.classList.add('d-none');
    return;
  }

  var data = JSON.parse(dataEl.textContent);
  var palette = ['#6f4e37', '#c08552', '#e0a96d', '#8d6e63', '#4e8d7c', '#5b7db1',
                 '#b5651d', '#a1887f', '#d4a373', '#7b9e87', '#9c6644', '#c9ada7'];

  function percentText(p) {
    return String(p).replace(/\.0$/, '').replace('.', ',') + '%';
  }

  new window.Chart(canvas, {
    type: 'pie',
    data: {
      labels: data.labels.map(function (name, i) { return name + ' — ' + percentText(data.percents[i]); }),
      datasets: [{
        data: data.quantities,
        backgroundColor: data.labels.map(function (_, i) { return palette[i % palette.length]; }),
        borderColor: '#fff',
        borderWidth: 2
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: true,
      plugins: {
        legend: { position: 'bottom' },
        tooltip: {
          callbacks: {
            label: function (ctx) {
              var i = ctx.dataIndex;
              return ' ' + data.labels[i] + ': ' + data.quantities[i] + ' phần (' + percentText(data.percents[i]) + ')';
            }
          }
        }
      }
    }
  });
})();
